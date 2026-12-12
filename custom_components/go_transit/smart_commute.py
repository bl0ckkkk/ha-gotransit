"""Publish one route snapshot for all commute entities without additional polling."""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.core import callback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from . import parsers
from .commute import plan_commute, travel_settings
from .const import (
    BUFFER_DEFAULTS,
    CONF_TRAVEL_TIME_FIXED,
    CONF_TRAVEL_TIME_SENSOR,
    DEFAULT_TRAVEL_TIME_FIXED,
    INTERVAL_DEPARTURES,
)

_LOGGER = logging.getLogger(__name__)


def setup_commute(hass, entry, departures):
    """Listen to this route, its travel sensor and the clock until entry unload."""
    settings = {
        key: entry.options.get(key, entry.data.get(key, default))
        for key, default in BUFFER_DEFAULTS.items()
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

    def build_snapshot():
        now = dt_util.now().replace(microsecond=0)
        state = hass.states.get(sensor) if sensor else None
        travel = travel_settings(settings, state.state if state else None)
        data = departures.data or {}
        if departures._service_paused():
            data = {"service_paused": True}
        elif not departures.last_update_success:
            data = {}
        elif data.get("updated_at"):
            updated = dt_util.parse_datetime(data["updated_at"])
            if not updated or now - updated > timedelta(
                seconds=2 * INTERVAL_DEPARTURES
            ):
                data = {}
        plan = plan_commute(data, now, travel["required_minutes"])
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
            "summary": plan.summary(
                departures.from_stop_name, departures.to_stop_name, now.date()
            ),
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
        update_method=refresh,
        always_update=False,
    )

    @callback
    def recalculate(_event=None):
        snapshot = build_snapshot()
        if snapshot != commute.data:
            commute.async_set_updated_data(snapshot)

    entry.async_on_unload(departures.async_add_listener(recalculate))
    # Tick at the minute and just past it so an expired deadline cannot linger.
    entry.async_on_unload(async_track_time_change(hass, recalculate, second=[0, 1]))
    if sensor:
        entry.async_on_unload(async_track_state_change_event(hass, sensor, recalculate))
    recalculate()
    return commute
