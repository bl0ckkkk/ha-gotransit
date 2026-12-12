"""Sanitized route health. Never include request paths, responses or error text."""

from datetime import datetime, timedelta

from .const import INTERVAL_DEPARTURES


def health_report(feeds, now):
    """Distinguish an expected pause, a partial poll and an expired schedule."""
    report = {}
    expired = False
    for name, feed in feeds.items():
        data = feed.data or {}
        last = feed.last_successful_request
        if feed._service_paused() or data.get("service_paused"):
            state = "paused"
        elif not feed.last_update_success or feed.poll_failed:
            state = "failed"
        elif name in ("guarantee", "consist") and not data.get("trip_number"):
            state = "idle"
        elif not last:
            state = "unknown"
        else:
            state = "ok"
        if (
            name == "departures"
            and state != "paused"
            and (
                "direct_trains" not in data
                or "boarding_updates" not in data
                or (data["direct_trains"] and "excluded_trips" not in data)
            )
        ):
            state = "failed"
        if state not in ("paused", "idle"):
            from_time = data.get("updated_at") if name == "departures" else last
            interval = (
                timedelta(seconds=INTERVAL_DEPARTURES)
                if name == "departures"
                else feed.update_interval
            )
            if from_time and now - datetime.fromisoformat(from_time) > 2 * interval:
                state = "stale"
                if name == "departures":
                    expired = True
        report[name] = {
            "status": state,
            "last_success": last,
            "failed_requests": feed.failed_requests,
        }

    departure = report["departures"]["status"]
    if departure == "paused":
        status = "paused"
    elif expired:
        status = "stale"
    elif not feeds["departures"].last_update_success or "direct_trains" not in (
        feeds["departures"].data or {}
    ):
        status = "offline"
    elif any(
        row["status"] in ("failed", "unknown", "stale") for row in report.values()
    ):
        status = "degraded"
    else:
        status = "healthy"
    return status, report
