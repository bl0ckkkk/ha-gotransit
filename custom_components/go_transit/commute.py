"""Smart Commute planning, independent of Home Assistant and network I/O."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from math import ceil, isfinite

from .const import BUFFER_DEFAULTS, CONF_TRAVEL_TIME_FIXED, DEFAULT_TRAVEL_TIME_FIXED
from .parsers import _parse_api_time


def travel_settings(settings: dict, reading: str | None) -> dict:
    """Use the route fallback when the travel sensor cannot supply minutes."""
    try:
        travel = float(reading)
    except (ValueError, TypeError, OverflowError):
        travel = None
    live = travel is not None and isfinite(travel) and 0 <= travel < 1440
    if not live:
        travel = settings.get(CONF_TRAVEL_TIME_FIXED, DEFAULT_TRAVEL_TIME_FIXED)
    buffers = {
        key: settings.get(key, default) for key, default in BUFFER_DEFAULTS.items()
    }
    return {
        **buffers,
        "travel_minutes": travel,
        "travel_source": "sensor" if live else "fixed",
        "required_minutes": ceil(travel) + sum(buffers.values()),
    }


@dataclass(frozen=True)
class Train:
    number: str
    scheduled: datetime
    departure: datetime
    arrival: datetime
    leave_by: datetime
    arrival_source: str

    def attributes(self) -> dict:
        return {
            "trip_number": self.number,
            "scheduled_departure": self.scheduled.isoformat(),
            "departure": self.departure.isoformat(),
            "arrival": self.arrival.isoformat(),
            "leave_by": self.leave_by.isoformat(),
            "arrival_source": self.arrival_source,
        }


@dataclass(frozen=True)
class Plan:
    status: str
    first: Train | None = None
    best: Train | None = None
    minutes_until_leave: int | None = None

    @property
    def minutes_saved(self) -> int:
        if self.first and self.best:
            return int((self.first.arrival - self.best.arrival).total_seconds() / 60)
        return 0

    def summary(self, origin: str, destination: str, today) -> str:
        """Keep the state readable by Assist and within HA's 255-character limit."""
        trip = self.best
        if not trip:
            return {
                "paused": "Outside service hours",
                "unavailable": "Schedule unavailable",
                "no_match": "No reachable direct train in the current schedule",
            }[self.status]

        def clock(value):
            day = " tomorrow" if value.date() > today else ""
            return value.strftime("%I:%M %p").lstrip("0") + day

        time = "now" if not self.minutes_until_leave else f"by {clock(trip.leave_by)}"
        eta = "around" if trip.arrival_source == "estimated" else "at"
        text = (
            f"Leave {time} for the {clock(trip.departure)} train "
            f"#{trip.number[:16]} from {origin[:42]}. "
            f"Arrive at {destination[:42]} {eta} {clock(trip.arrival)}."
        )
        if self.minutes_saved:
            text += f" Save {self.minutes_saved} min over the next train."
        return text[:255]


def plan_commute(data: dict, now: datetime, required_minutes: int) -> Plan:
    """Compare reachable direct trains. Never rely on a delay to make a train."""
    if data.get("service_paused"):
        return Plan("paused")
    if "direct_trains" not in data:
        return Plan("unavailable")

    candidates = []
    updates = data.get("boarding_updates", {})
    excluded = data.get("excluded_trips", set())
    for row in data["direct_trains"]:
        number = str(row.get("trip_number") or "").strip()
        start = _parse_api_time(row.get("departure_datetime"))
        end = _parse_api_time(row.get("arrival_datetime"))
        if (
            not number
            or number in excluded
            or not start
            or not end
            or start.year == 1900
            or end <= start
        ):
            continue
        update = updates.get((number, start.date()), {})
        if update.get("cancelled"):
            continue
        prediction = _parse_api_time(update.get("computed"))
        if not prediction or prediction.year == 1900:
            prediction = start
        # Carry a positive boarding delay into the estimated arrival only once.
        delay = max(timedelta(0), prediction - start)
        scheduled = start.replace(tzinfo=now.tzinfo)
        departure = prediction.replace(tzinfo=now.tzinfo)
        deadline = min(scheduled, departure) - timedelta(minutes=required_minutes)
        deadline = deadline.replace(second=0, microsecond=0)
        if deadline < now or departure <= now:
            continue
        candidates.append(
            Train(
                number,
                scheduled,
                departure,
                (end + delay).replace(tzinfo=now.tzinfo),
                deadline,
                "estimated" if delay else "scheduled",
            )
        )

    if not candidates:
        return Plan("no_match")
    first = min(candidates, key=lambda trip: (trip.departure, trip.arrival))
    best = min(candidates, key=lambda trip: (trip.arrival, trip.departure))
    remaining = ceil((best.leave_by - now).total_seconds() / 60)
    return Plan("ready", first, best, remaining)
