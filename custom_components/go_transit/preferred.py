"""Recurring direct train by local timetable time, independent of Smart Commute."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from math import ceil

from .commute import Plan, Train, scheduled_trains
from .const import WEEKDAYS


def preferred_time(now, departure, start, end):
    """Anchor an after-midnight train to the upcoming date in an overnight window."""
    if not departure:
        return None
    clock = time.fromisoformat(departure)
    day = now.date()
    try:
        opening, closing = time.fromisoformat(start), time.fromisoformat(end)
    except (TypeError, ValueError):
        pass
    else:
        if opening > closing and now.time() >= opening and clock <= closing:
            day += timedelta(days=1)
    return datetime.combine(day, clock, now.tzinfo)


@dataclass(frozen=True)
class Preferred:
    status: str
    scheduled: datetime | None = None
    train: Train | None = None
    backup: Train | None = None
    platform: str | None = None
    delay_minutes: int | None = None
    suggestion: Train | None = None

    def reminder(self, now, target):
        """Never substitute a different trip for a preferred reminder."""
        if (not self.train or self.status not in ("scheduled", "on_time", "delayed", "early")
                or self.train.leave_by < now):
            return Plan("no_match", target=target)
        remaining = ceil((self.train.leave_by - now).total_seconds() / 60)
        return Plan(
            "ready", best=self.train, minutes_until_leave=remaining,
            backup=self.backup, target=target,
        )


def route_rows(data):
    """Combine both schedule windows by departure, favouring the focused query."""
    rolling = data.get("direct_trains", []) + data.get("later_trains", [])
    focused = data.get("preferred_rows", [])
    if not focused:
        return rolling
    return list({row.get("departure_datetime"): row for row in [*rolling, *focused]}.values())


def plan_preferred(data, now, scheduled, days, travel):
    """Match the scheduled minute first. Only then join today's live trip data."""
    if scheduled is None:
        return Preferred("disabled")
    if WEEKDAYS[scheduled.weekday()] not in days:
        return Preferred("off_day", scheduled)
    if data.get("service_paused"):
        return Preferred("paused", scheduled)
    if "direct_trains" not in data:
        return Preferred("unavailable", scheduled)
    clock = scheduled.strftime("%H:%M")
    current_lookup = data.get("lookup_train", clock) == clock
    if current_lookup and data.get("preferred_unavailable"):
        return Preferred("unavailable", scheduled)
    rows = route_rows(data)
    train = backup = suggestion = None
    cancelled = False
    for trip, excluded in scheduled_trains(
        rows, data, now, travel["travel_minutes"], travel["parking_minutes"],
        travel["walking_minutes"], travel["boarding_minutes"], travel["final_leg_minutes"],
    ):
        if trip.scheduled.replace(second=0, microsecond=0) == scheduled:
            train, cancelled = trip, excluded
        elif not excluded and trip.leave_by >= now and trip.departure > now:
            if trip.scheduled > scheduled and (not backup or trip.departure < backup.departure):
                backup = trip
            # A nearby train is only a suggestion. A one-day change to the
            # schedule is not evidence that a recurring preference should move.
            distance = abs(trip.scheduled - scheduled)
            if (trip.scheduled.date() == scheduled.date() and distance <= timedelta(minutes=30)
                    and (not suggestion or distance < abs(suggestion.scheduled - scheduled))):
                suggestion = trip

    if not train:
        if now >= scheduled:
            return Preferred("missed", scheduled, backup=backup)
        if data.get("preferred_pending") or not current_lookup:
            return Preferred("pending", scheduled)
        return Preferred("no_match", scheduled, backup=backup, suggestion=suggestion)

    update = data.get("boarding_updates", {}).get((train.number, scheduled.date()), {})
    delay = update.get("delay_minutes")
    if train.has_prediction:
        delay = int((train.departure - train.scheduled).total_seconds() / 60)
    if cancelled:
        status = "cancelled"
    elif train.departure <= now:
        status = "missed"
    elif delay:
        status = "delayed" if delay > 0 else "early"
    else:
        status = "on_time" if train.has_prediction or delay == 0 else "scheduled"
    return Preferred(status, scheduled, train, backup, update.get("platform"), delay)
