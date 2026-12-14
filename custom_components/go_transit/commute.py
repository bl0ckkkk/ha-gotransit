"""Smart Commute planning, independent of Home Assistant and network I/O."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from math import ceil, isfinite

from .const import (
    BUFFER_DEFAULTS,
    CONF_TRAVEL_TIME_FIXED,
    DEFAULT_TRAVEL_TIME_FIXED,
    WEEKDAYS,
)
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


def commute_window(now, settings, workday, start, end):
    """Return local alert eligibility and a deadline anchored to the commute."""
    clock = now.time().replace(second=0, microsecond=0)
    try:
        opening, closing = time.fromisoformat(start), time.fromisoformat(end)
    except (TypeError, ValueError):
        # A legacy route may contain an empty or malformed commute window.
        return False, None
    overnight = opening > closing
    inside = (
        (clock >= opening or clock <= closing)
        if overnight
        else opening <= clock <= closing
    )
    enabled = (
        inside
        and WEEKDAYS[now.weekday()] in settings["commute_days"]
        and (not settings["workday_sensor"] or workday == "on")
    )
    if not settings["arrive_by"]:
        return enabled, None
    target = datetime.combine(
        now.date(), time.fromisoformat(settings["arrive_by"]), now.tzinfo
    )
    if overnight and clock >= opening and target.time() < opening:
        target += timedelta(days=1)
    # After the deadline resume normal recommendations without labelling
    # every train for the rest of the day as late.
    return (enabled, target) if now <= target else (False, None)


@dataclass(frozen=True)
class Train:
    number: str
    scheduled: datetime
    departure: datetime
    arrival: datetime
    leave_by: datetime
    arrival_source: str
    door_eta: datetime
    has_prediction: bool
    station_arrival_target: datetime
    walk_start: datetime
    platform_by: datetime

    def attributes(self) -> dict:
        return {
            "trip_number": self.number,
            "scheduled_departure": self.scheduled.isoformat(),
            "departure": self.departure.isoformat(),
            "arrival": self.arrival.isoformat(),
            "leave_by": self.leave_by.isoformat(),
            "station_arrival_target": self.station_arrival_target.isoformat(),
            "walk_start": self.walk_start.isoformat(),
            "platform_by": self.platform_by.isoformat(),
            "arrival_source": self.arrival_source,
            "door_eta": self.door_eta.isoformat(),
            "has_prediction": self.has_prediction,
        }


@dataclass(frozen=True)
class Plan:
    status: str
    first: Train | None = None
    best: Train | None = None
    minutes_until_leave: int | None = None
    fastest: Train | None = None
    backup: Train | None = None
    target: datetime | None = None

    @property
    def margin(self):
        if self.best and self.target:
            return int((self.target - self.best.door_eta).total_seconds() // 60)
        return None

    @property
    def target_status(self):
        if self.target is None:
            return "disabled"
        if self.margin is None:
            return self.status
        return "on_time" if self.margin >= 0 else "late"

    @property
    def minutes_saved(self) -> int:
        if self.first and self.best:
            return max(
                0, int((self.first.arrival - self.best.arrival).total_seconds() / 60)
            )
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
        if trip.station_arrival_target < trip.walk_start:
            text = f"Leave {time}. Reach the lot by {clock(trip.station_arrival_target)}. Take the"
        else:
            text = f"Leave {time} for the"
        text += (
            f" {clock(trip.departure)} train #{trip.number[:16]} from {origin[:42]}. "
            f"Arrive at {destination[:42]} {eta} {clock(trip.arrival)}."
        )
        if trip.door_eta != trip.arrival:
            text += f" Final ETA {clock(trip.door_eta)}."
        if self.margin is not None:
            text += (
                f" {self.margin} min to spare."
                if self.margin > 0
                else " Right on target."
                if not self.margin
                else f" {-self.margin} min late."
            )
        elif self.minutes_saved:
            text += f" Save {self.minutes_saved} min over the next train."
        return text[:255]


def scheduled_trains(
    rows, data, now, travel_minutes, parking_minutes, walking_minutes,
    boarding_minutes, final_minutes,
):
    """Use identical trip matching and station deadlines for both planners."""
    updates = data.get("boarding_updates", {})
    excluded = data.get("excluded_trips", set())
    for row in rows:
        number = str(row.get("trip_number") or "").strip()
        start = _parse_api_time(row.get("departure_datetime"))
        end = _parse_api_time(row.get("arrival_datetime"))
        if (
            not number
            or not start
            or not end
            or start.year == 1900
            or end <= start
        ):
            continue
        update = updates.get((number, start.date()), {})
        cancelled = number in excluded or bool(update.get("cancelled"))
        prediction = _parse_api_time(update.get("computed"))
        has_prediction = bool(prediction and prediction.year != 1900)
        if not has_prediction:
            prediction = start
        # Carry a positive boarding delay into the estimated arrival only once.
        delay = max(timedelta(0), prediction - start)
        scheduled = start.replace(tzinfo=now.tzinfo)
        departure = prediction.replace(tzinfo=now.tzinfo)
        # Work back from the earliest departure. Traffic only affects the drive.
        boarding = min(scheduled, departure).replace(second=0, microsecond=0)
        platform_by = boarding - timedelta(minutes=boarding_minutes)
        walk_start = platform_by - timedelta(minutes=walking_minutes)
        station_target = walk_start - timedelta(minutes=parking_minutes)
        deadline = station_target - timedelta(minutes=ceil(travel_minutes))
        arrival = (end + delay).replace(tzinfo=now.tzinfo)
        yield Train(
            number,
            scheduled,
            departure,
            arrival,
            deadline,
            "estimated" if delay else "scheduled",
            arrival + timedelta(minutes=final_minutes),
            has_prediction,
            station_target,
            walk_start,
            platform_by,
        ), cancelled


def plan_commute(
    data: dict,
    now: datetime,
    travel_minutes: float,
    *,
    parking_minutes: int = 0,
    walking_minutes: int = 0,
    boarding_minutes: int = 0,
    final_minutes: int = 0,
    target: datetime | None = None,
) -> Plan:
    """Compare reachable direct trains. Never rely on a delay to make a train."""
    if data.get("service_paused"):
        return Plan("paused", target=target)
    if "direct_trains" not in data:
        return Plan("unavailable", target=target)

    candidates = [
        train
        for train, cancelled in scheduled_trains(
            data["direct_trains"], data, now, travel_minutes, parking_minutes,
            walking_minutes, boarding_minutes, final_minutes,
        )
        if not cancelled and train.leave_by >= now and train.departure > now
    ]
    if not candidates:
        return Plan("no_match", target=target)
    first = min(candidates, key=lambda trip: (trip.departure, trip.arrival))
    fastest = min(candidates, key=lambda trip: (trip.arrival, trip.departure))
    best = fastest
    if target:
        eligible = [trip for trip in candidates if trip.door_eta <= target]
        # Prefer the latest safe leave time, then the greatest remaining margin.
        best = max(
            eligible,
            key=lambda trip: (trip.leave_by, -trip.arrival.timestamp()),
            default=fastest,
        )
    backup = min(
        (
            trip
            for trip in candidates
            if trip.departure > best.departure
            and trip.leave_by > best.leave_by
            and trip.number != best.number
        ),
        key=lambda trip: (trip.departure, trip.arrival),
        default=None,
    )
    remaining = ceil((best.leave_by - now).total_seconds() / 60)
    return Plan("ready", first, best, remaining, fastest, backup, target)
