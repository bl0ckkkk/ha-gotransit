"""Pure parsing functions for GO Transit API responses.

These are deliberately free of any I/O, Home Assistant, or aiohttp dependency
so they can be unit-tested in isolation. Each takes a decoded JSON dict and
returns plain Python structures.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any


def _as_list(value: Any) -> list:
    """The GO API returns single items as a dict and multiples as a list.
    Normalise to always be a list. None/missing becomes []."""
    if value is None:
        return []
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return value
    return []


def _parse_api_time(value):
    """Parse the GO API datetime format 'YYYY-MM-DD HH:MM:SS' into a datetime.
    Also tolerates a bare 'HH:MM'. Returns None on failure."""
    if not value or not isinstance(value, str):
        return None
    value = value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def _hhmm(value):
    """Extract 'HH:MM' display string from an API datetime, or None."""
    dt = _parse_api_time(value)
    return dt.strftime("%H:%M") if dt else None


def _valid_coord(value):
    """GO uses -1.0 as a 'no GPS' sentinel. Return float or None."""
    try:
        f = float(value)
    except (ValueError, TypeError):
        return None
    if f == -1.0 or f == 0.0:
        return None
    return f


def parse_delay(obj: dict) -> int | None:
    """Extract delay in minutes from a trip/line object.
    Tries explicit delay fields first, then computes scheduled vs computed
    using the API's 'YYYY-MM-DD HH:MM:SS' datetime format."""
    for key in ("DelayMinutes", "Delay", "DelayInMinutes"):
        val = obj.get(key)
        if val is not None:
            try:
                return int(val)
            except (ValueError, TypeError):
                pass
    sched = _parse_api_time(obj.get("ScheduledTime") or obj.get("ScheduledDepartureTime"))
    actual = _parse_api_time(obj.get("ActualTime") or obj.get("ComputedDepartureTime"))
    if sched and actual and sched != actual:
        return int((actual - sched).total_seconds() / 60)
    return None


def parse_next_service(raw: dict, line_code: str, destination: str = "") -> dict | None:
    """Parse Stop/NextService into the soonest departure toward `destination`.

    The API returns a flat Lines array mixing every direction from the stop
    (Aldershot, Union, West Harbour, ...). DirectionCode is the same line code
    for all of them, so we filter by DirectionName containing the destination
    station name, then pick the EARLIEST departure by actual clock time
    (TripOrder is per-direction and unreliable across mixed directions).

    Times come as 'YYYY-MM-DD HH:MM:SS'. Coordinates use -1.0 as 'no GPS'."""
    lines = _as_list((raw.get("NextService") or {}).get("Lines"))

    # Filter by line code (trailing whitespace tolerated)
    candidates = [
        ln for ln in lines
        if not line_code or str(ln.get("LineCode", "")).strip().upper() == line_code.strip().upper()
    ]

    # Filter by destination station name if provided (case-insensitive substring)
    if destination:
        dest_l = destination.strip().lower()
        matched = [
            ln for ln in candidates
            if dest_l in str(ln.get("DirectionName", "")).lower()
        ]
        # Only narrow if we actually found destination matches; otherwise keep all
        if matched:
            candidates = matched

    if not candidates:
        return None

    # Sort by actual departure clock time, earliest first
    def _dep_key(ln):
        dt = _parse_api_time(ln.get("ComputedDepartureTime") or ln.get("ScheduledDepartureTime"))
        return dt or datetime.max
    candidates.sort(key=_dep_key)

    ln = candidates[0]
    return {
        "trip_number": ln.get("TripNumber"),
        "destination": str(ln.get("DirectionName", "")).strip(),
        "line_code": str(ln.get("LineCode", "")).strip(),
        "line_name": ln.get("LineName"),
        "service_type": ln.get("ServiceType"),
        "direction_code": str(ln.get("DirectionCode", "")).strip(),
        "scheduled_time": _hhmm(ln.get("ScheduledDepartureTime")),
        "computed_time": _hhmm(ln.get("ComputedDepartureTime")),
        "scheduled_datetime": ln.get("ScheduledDepartureTime"),
        "computed_datetime": ln.get("ComputedDepartureTime"),
        "departure_status": ln.get("DepartureStatus"),
        "scheduled_platform": ln.get("ScheduledPlatform"),
        "actual_platform": ln.get("ActualPlatform") or None,
        "status": ln.get("Status"),
        "delay_minutes": parse_delay(ln),
        "latitude": _valid_coord(ln.get("Latitude")),
        "longitude": _valid_coord(ln.get("Longitude")),
        "update_time": _hhmm(ln.get("UpdateTime")),
        "is_cancelled": False,
    }


def boarding_updates(raw: dict) -> dict:
    """Index stop predictions by trip and service date, including later trains."""
    updates = {}
    for line in _as_list((raw.get("NextService") or {}).get("Lines")):
        scheduled = _parse_api_time(line.get("ScheduledDepartureTime"))
        number = str(line.get("TripNumber") or "").strip()
        if number and scheduled:
            updates[number, scheduled.date()] = {
                "computed": line.get("ComputedDepartureTime"),
                "platform": str(line.get("ActualPlatform") or "").strip() or None,
                "delay_minutes": parse_delay(line),
                "cancelled": (
                    str(line.get("IsCancelled")).lower() == "true"
                    or any(str(line.get(key)).lower() in ("cancelled", "canceled")
                           for key in ("Status", "DepartureStatus"))
                ),
            }
    return updates


def parse_consist(raw: dict, trip_number: str) -> dict:
    """Parse Fleet/Consist/All and join to trip_number via RemainingTrip."""
    result = {
        "coach_count": None, "engine_number": None,
        "consist_number": None, "lineup": [],
    }
    if not trip_number:
        return result
    consists = _as_list((raw.get("AllConsists") or {}).get("Consists"))
    matched = None
    for consist in consists:
        for trip in _as_list(consist.get("RemainingTrip")):
            if str(trip.get("Number", "")).strip() == str(trip_number).strip():
                matched = consist
                break
        if matched:
            break
    if matched:
        lineup = _as_list(matched.get("Lineup"))
        lineup_sorted = sorted(lineup, key=lambda c: c.get("Order", 0))
        result.update({
            "coach_count": matched.get("CoachCount"),
            "engine_number": matched.get("EngineNumber"),
            "consist_number": matched.get("Number"),
            "lineup": [
                {"order": c.get("Order"), "type": c.get("Type"), "number": c.get("Number")}
                for c in lineup_sorted
            ],
        })
    return result


def parse_exceptions(raw: dict, trip_number: str, from_stop_code: str) -> dict:
    """Parse Exceptions/All for cancellation status of a given trip/stop."""
    result = {
        "is_cancelled": False,
        "stop_is_cancelled": False,
        "stop_is_stopping": True,
        "stop_actual_time": None,
        "matched": False,
    }
    if not trip_number:
        return result
    for exc_trip in _as_list(raw.get("Trip")):
        if str(exc_trip.get("TripNumber", "")).strip() != str(trip_number).strip():
            continue
        result["matched"] = True
        result["is_cancelled"] = str(exc_trip.get("IsCancelled", "false")).lower() == "true"
        for stop in _as_list(exc_trip.get("Stop")):
            if str(stop.get("Code", "")).upper() == from_stop_code.upper():
                result["stop_is_cancelled"] = str(stop.get("IsCancelled", "false")).lower() == "true"
                result["stop_is_stopping"] = str(stop.get("IsStopping", "true")).lower() == "true"
                result["stop_actual_time"] = stop.get("ActualTime")
                break
        break
    return result


def stop_unavailable(exception: dict) -> bool:
    """A cancelled train or skipped stop cannot serve the configured journey."""
    return (exception["is_cancelled"] or exception["stop_is_cancelled"]
            or not exception["stop_is_stopping"])


def parse_guarantee(raw: dict, from_stop_code: str) -> dict:
    """Parse ServiceGuarantee for whether a refund guarantee applies."""
    result = {"guarantee_active": False, "affected_stops": [], "reason": None}
    stops = _as_list((raw.get("Stops") or {}).get("Stop"))
    if not stops:
        return result
    result["guarantee_active"] = True
    reason = None
    affected = []
    for stop in stops:
        affected.append({
            "stop_code": stop.get("Code"),
            "scope": stop.get("Scope"),
            "reason": stop.get("ReasonEn"),
        })
        if str(stop.get("Code", "")).upper() == from_stop_code.upper():
            reason = stop.get("ReasonEn")
    result["affected_stops"] = affected
    result["reason"] = reason or (affected[0]["reason"] if affected else None)
    return result


def parse_alerts(raw: dict, line_code: str) -> list[dict]:
    """Parse ServiceAlert/All filtered to a line (plus system-wide alerts)."""
    all_alerts = _as_list((raw.get("ServiceAlerts") or {}).get("ServiceAlert"))
    filtered = [
        a for a in all_alerts
        if not line_code
        or line_code.upper() in str(a.get("AffectedLines", "")).upper()
        or not a.get("AffectedLines")
    ]
    return [
        {
            "id": a.get("AlertId"),
            "header": a.get("HeaderText"),
            "description": a.get("DescriptionText"),
            "effect": a.get("Effect"),
            "start": a.get("ActivePeriodStart"),
            "end": a.get("ActivePeriodEnd"),
        }
        for a in filtered
    ]


def parse_trains(raw: dict, line_code: str) -> list[dict]:
    """Parse ServiceataGlance/Trains/All filtered to a line.

    The feed nests live trips under Trips.Trip. Each trip carries its delay
    as DelaySeconds, motion as IsInMotion, destination as Display, and uses
    -1.0 as the 'no GPS' sentinel for coordinates."""
    trips = _as_list((raw.get("Trips") or {}).get("Trip"))
    line_trains = [
        t for t in trips
        if not line_code or str(t.get("LineCode", "")).strip().upper() == line_code.strip().upper()
    ]
    result = []
    for t in line_trains:
        delay_sec = t.get("DelaySeconds")
        try:
            delay_min = round(int(delay_sec) / 60) if delay_sec is not None else None
        except (ValueError, TypeError):
            delay_min = None
        result.append({
            "trip_number": t.get("TripNumber"),
            "direction": t.get("VariantDir"),
            "destination": str(t.get("Display", "")).strip() or None,
            "latitude": _valid_coord(t.get("Latitude")),
            "longitude": _valid_coord(t.get("Longitude")),
            "next_stop": t.get("NextStopCode"),
            "at_station": t.get("AtStationCode") or None,
            "in_motion": bool(t.get("IsInMotion")),
            "cars": t.get("Cars"),
            "status": "In motion" if t.get("IsInMotion") else "Stopped",
            "delay_minutes": delay_min,
        })
    return result


def parse_journey(raw: dict, *, direct_line: str | None = None) -> list[dict]:
    """Parse Schedule/Journey into a flat list of upcoming departures.

    SchJourneys holds one (or few) journey groups; each group's Services list
    is the set of itinerary *options*. Every Service is one option whose legs
    sit under Trips.Trip (more than one leg = a transfer). We emit one row per
    Service — departure = Service.StartTime, arrival = Service.EndTime, trip =
    the first leg's Number (the train you board) — then dedupe by departure
    time keeping the option with the fewest transfers (the direct train wins
    over connecting variants) and sort by departure. Times come as
    'YYYY-MM-DD HH:MM:SS'."""
    by_departure = {}
    for journey in _as_list(raw.get("SchJourneys")):
        for service in _as_list(journey.get("Services")):
            trips = _as_list((service.get("Trips") or {}).get("Trip"))
            if not trips:
                continue
            first_trip = trips[0]
            dep_dt = service.get("StartTime")
            try:
                transfers = int(service.get("transferCount", len(trips) - 1))
            except (ValueError, TypeError):
                transfers = max(len(trips) - 1, 0)
            # Filter before deduplication so a bus at the same time cannot
            # hide a direct train. None preserves the public schedule format.
            if direct_line is not None:
                line = str(first_trip.get("Line") or "").strip().upper()
                if (len(trips) != 1 or transfers != 0
                        or str(first_trip.get("Type", "")).strip().upper() not in ("T", "TRAIN")
                        or (direct_line and line != direct_line.strip().upper())):
                    continue
            row = {
                "trip_number": first_trip.get("Number"),
                "departure_time": _hhmm(dep_dt),
                "arrival_time": _hhmm(service.get("EndTime")),
                "departure_datetime": dep_dt,
                "arrival_datetime": service.get("EndTime"),
                "duration": service.get("Duration"),
                "line": first_trip.get("Line"),
                "destination": str(first_trip.get("Display", "")).strip() or None,
                "transfers": transfers,
            }
            existing = by_departure.get(dep_dt)
            if direct_line is not None:
                # Two different trains may share a departure, but arrive at different times.
                by_departure[(dep_dt, str(row["trip_number"]))] = row
            elif existing is None or transfers < existing["transfers"]:
                by_departure[dep_dt] = row
    return sorted(by_departure.values(), key=lambda r: r["departure_datetime"] or "")


def in_commute_window(start_str: str, end_str: str, now_time=None) -> bool:
    """True if now_time (defaults to current) is within the window.
    Handles overnight windows (start > end)."""
    if now_time is None:
        now_time = datetime.now().time()
    try:
        start = datetime.strptime(start_str, "%H:%M").time()
        end = datetime.strptime(end_str, "%H:%M").time()
    except ValueError:
        return False
    if start <= end:
        return start <= now_time <= end
    return now_time >= start or now_time <= end


def minutes_until(departure_time: str, now_dt=None) -> int | None:
    """Minutes from now until a departure.

    Accepts either a full 'YYYY-MM-DD HH:MM:SS' datetime (preferred — has the
    date, so no rollover guessing needed) or a bare 'HH:MM'. Returns None if
    unparseable."""
    if not departure_time:
        return None
    if now_dt is None:
        now_dt = datetime.now()
    # API times are naive local (Toronto wall-clock). Callers pass HA's
    # tz-aware dt_util.now(); strip tzinfo so the subtraction stays naive.
    if now_dt.tzinfo is not None:
        now_dt = now_dt.replace(tzinfo=None)
    dep = _parse_api_time(departure_time)
    if dep is None:
        return None
    # If the parsed value has no real date (bare HH:MM -> year 1900), anchor to today
    if dep.year == 1900:
        dep = now_dt.replace(hour=dep.hour, minute=dep.minute, second=0, microsecond=0)
        diff = int((dep - now_dt).total_seconds() / 60)
        if diff < -180:
            diff += 24 * 60
        return diff
    return int((dep - now_dt).total_seconds() / 60)


def is_catchable(
    minutes_to_departure: int | None,
    travel_minutes: float | None,
    is_cancelled: bool,
    buffer_minutes: int = 2,
) -> bool:
    """Decide whether the user can still make the train from their platform.

    catchable = (time until departure) >= (travel time + safety buffer).
    Cancelled trains stay catchable=True so the user redirects to the next train.
    If we lack data to decide, default to True (fail open — don't tell someone
    they've missed a train when we're not sure)."""
    if is_cancelled:
        return True
    if minutes_to_departure is None or travel_minutes is None:
        return True
    return minutes_to_departure >= (travel_minutes + buffer_minutes)


def in_service_hours(start_str: str, end_str: str, now_time=None) -> bool:
    """Whether trains are running now (reuses overnight-window logic)."""
    return in_commute_window(start_str, end_str, now_time)
