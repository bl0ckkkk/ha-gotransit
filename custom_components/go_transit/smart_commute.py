"""Publish one route snapshot for all commute entities without additional polling."""

from __future__ import annotations

import logging
from datetime import timedelta
from math import ceil

from homeassistant.core import callback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from . import parsers
from .commute import commute_window, plan_commute, travel_settings
from .const import (
    BUFFER_DEFAULTS,
    COMMUTE_DEFAULTS,
    CONF_TRAVEL_TIME_FIXED,
    CONF_TRAVEL_TIME_SENSOR,
    DEFAULT_TRAVEL_TIME_FIXED,
    PREFERRED_DEFAULTS,
    WEEKDAYS,
)
from .health import health_report
from .preferred import plan_preferred, preferred_time

_LOGGER = logging.getLogger(__name__)


def _reading(hass, entity_id, now):
    """A missing or stale sensor uses the configured fallback."""
    state = hass.states.get(entity_id) if entity_id else None
    reported = getattr(state, "last_reported", None)
    if reported and now - reported > timedelta(minutes=15):
        return None, True
    return (state.state if state else None), False


def setup_commute(hass, entry, departures, feeds=None):
    """Listen to this route, its travel sensor and the clock until entry unload."""
    settings = {
        key: entry.options.get(key, entry.data.get(key, default))
        for key, default in {**BUFFER_DEFAULTS, **COMMUTE_DEFAULTS, **PREFERRED_DEFAULTS}.items()
    }
    settings[CONF_TRAVEL_TIME_FIXED] = entry.options.get(
        CONF_TRAVEL_TIME_FIXED,
        entry.data.get(CONF_TRAVEL_TIME_FIXED, DEFAULT_TRAVEL_TIME_FIXED),
    )
    sensor = (
        (
            entry.options.get(
                CONF_TRAVEL_TIME_SENSOR, entry.data.get(CONF_TRAVEL_TIME_SENSOR)
            )
            or ""
        )
        .strip()
        .lower()
    )

    feeds = feeds or {"departures": departures}
    final_sensor = settings["final_leg_sensor"]
    workday_sensor = settings["workday_sensor"]

    def build_snapshot():
        now = dt_util.now().replace(microsecond=0)
        reading, stale_drive = _reading(hass, sensor, now)
        final, stale_final = _reading(hass, final_sensor, now)
        travel = travel_settings(settings, reading)
        last_leg = travel_settings(
            {CONF_TRAVEL_TIME_FIXED: settings["final_leg_minutes"]}, final
        )
        travel["final_leg_minutes"] = ceil(last_leg["travel_minutes"])
        travel["final_leg_source"] = last_leg["travel_source"]
        workday = hass.states.get(workday_sensor) if workday_sensor else None
        active, target = commute_window(
            now,
            settings,
            workday.state if workday else None,
            departures.commute_start,
            departures.commute_end,
        )
        health, report = health_report(feeds, now)
        data = departures.data or {}
        if health == "paused":
            data = {"service_paused": True}
        elif health == "stale" or not departures.last_update_success:
            data = {}
        plan = plan_commute(
            data,
            now,
            travel["travel_minutes"],
            parking_minutes=travel["parking_minutes"],
            walking_minutes=travel["walking_minutes"],
            boarding_minutes=travel["boarding_minutes"],
            final_minutes=travel["final_leg_minutes"],
            target=target,
        )

        def confidence_for(choice):
            if health == "stale" or stale_drive or stale_final:
                return "stale"
            if not choice.best:
                return "offline" if choice.status == "unavailable" else choice.status
            if (sensor and travel["travel_source"] == "fixed") or (
                final_sensor and travel["final_leg_source"] == "fixed"
            ):
                return "fallback"
            if "excluded_trips" not in data:
                return "limited"
            return "live" if choice.best.has_prediction else "scheduled"

        scheduled = preferred_time(
            now, settings["preferred_train"], departures.commute_start, departures.commute_end
        )
        preferred = plan_preferred(data, now, scheduled, settings["preferred_days"], travel)
        # Active days follow the departure date, including overnight routes.
        preferred_window, _ = commute_window(
            now, {**settings, "commute_days": WEEKDAYS, "arrive_by": ""},
            workday.state if workday else None,
            departures.commute_start, departures.commute_end,
        )
        preferred_active = preferred_window and preferred.status not in (
            "disabled", "off_day", "pending", "paused", "unavailable"
        )
        use_preferred = bool(scheduled and settings["preferred_reminders"])
        preferred_plan = preferred.reminder(now, target)
        reminder = preferred_plan if use_preferred else plan
        confidence = confidence_for(plan)
        reminder_confidence = confidence_for(reminder) if use_preferred else confidence
        summary_args = (departures.from_stop_name, departures.to_stop_name, now.date())
        summary = plan.summary(*summary_args)
        alert = bool(
            preferred_active and settings["preferred_disruptions"]
            and not stale_drive and not stale_final and scheduled > now
        )
        dep = data.get("next_departure") or {}
        when = (
            dep.get("computed_datetime")
            or dep.get("scheduled_datetime")
            or dep.get("computed_time")
            or dep.get("scheduled_time")
        )
        minutes = parsers.minutes_until(when, now)
        cancelled = dep.get("is_cancelled", False)
        # Preserve the legacy Catchable sensor's redirect and fail-open semantics.
        catchable = bool(dep) and parsers.is_catchable(
            minutes, travel["required_minutes"], cancelled, buffer_minutes=0
        )
        return {
            "plan": plan,
            "from_stop": departures.from_stop_name,
            "to_stop": departures.to_stop_name,
            "commute_active": active,
            "confidence": confidence,
            "preferred": preferred,
            "preferred_alerts": alert,
            "preferred_catchable": bool(preferred_plan.best),
            "reminder": reminder,
            "reminder_source": "preferred" if use_preferred else "smart_commute",
            "reminder_confidence": reminder_confidence,
            "reminder_summary": reminder.summary(*summary_args) if use_preferred else summary,
            "api_health": health,
            "feed_status": report,
            "leave_now": bool(
                (preferred_active if use_preferred else active)
                and reminder.best
                and reminder.minutes_until_leave <= 1
                and reminder_confidence != "stale"
            ),
            "summary": summary,
            "travel": travel,
            "exceptions_checked": "excluded_trips" in data,
            "catchable": catchable,
            "catchable_attributes": {
                **travel,
                "minutes_to_departure": minutes,
                "departure_time": when,
                "trip_number": dep.get("trip_number"),
                "is_cancelled": cancelled,
                "travel_sensor": sensor,
                "updated_at": data.get("updated_at"),
            },
        }

    async def refresh():
        """Recompute locally for homeassistant.update_entity."""
        return build_snapshot()

    commute = DataUpdateCoordinator(
        hass,
        _LOGGER,
        name="go_transit_commute",
        config_entry=entry,
        update_method=refresh,
        always_update=False,
    )

    @callback
    def recalculate(_event=None):
        snapshot = build_snapshot()
        if snapshot != commute.data:
            commute.async_set_updated_data(snapshot)

    for feed in feeds.values():
        entry.async_on_unload(feed.async_add_listener(recalculate))
    # Tick at the minute and just past it so an expired deadline cannot linger.
    entry.async_on_unload(async_track_time_change(hass, recalculate, second=[0, 1]))
    for entity_id in {sensor, final_sensor, workday_sensor}:
        if entity_id:
            entry.async_on_unload(
                async_track_state_change_event(hass, entity_id, recalculate)
            )
    recalculate()
    return commute
