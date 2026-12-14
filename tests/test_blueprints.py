"""Exercise the importable notification templates with fictional route states."""

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from jinja2 import Environment, StrictUndefined

ROOT = Path(__file__).parents[1] / "blueprints" / "automation" / "go_transit"


class BlueprintLoader(yaml.SafeLoader):
    pass


def _input(loader, node):
    return {"input": loader.construct_scalar(node)}


BlueprintLoader.add_constructor("!input", _input)


def blueprint(name):
    with (ROOT / f"{name}.yaml").open(encoding="utf-8") as stream:
        loader = BlueprintLoader(stream)
        try:
            return loader.get_single_data()
        finally:
            loader.dispose()


def render(name, attrs, previous=None):
    document = blueprint(name)
    current = SimpleNamespace(state="new", name="Example", attributes=attrs)
    old = SimpleNamespace(state="old", attributes=previous or {})
    env = Environment(undefined=StrictUndefined, autoescape=False)
    env.globals.update(as_datetime=datetime.fromisoformat, as_local=lambda dt: dt)
    context = {"trigger": SimpleNamespace(from_state=old, to_state=current)}
    test = env.from_string(document["conditions"][0]["value_template"])
    if test.render(context).strip() != "True":
        return None
    text = env.from_string(document["actions"][0]["message"]).render(context)
    return text.strip() if name == "leave_now" else " ".join(text.split())


@pytest.mark.parametrize(
    "name", ["leave_now", "arrive_by", "platform_update", "api_health", "preferred_disruption", "advance_reminder"]
)
def test_route_and_phone_are_selected_by_user(name):
    doc = blueprint(name)
    assert doc["blueprint"]["domain"] == "automation"
    assert set(doc["blueprint"]["input"]) == {"route_entity", "phone"}
    assert doc["triggers"][0]["entity_id"] == {"input": "route_entity"}
    assert doc["actions"][0]["device_id"] == {"input": "phone"}
    assert doc["actions"][0]["domain"] == "mobile_app"


def test_leave_reminder_with_or_without_backup():
    attrs = {"summary": "Leave now.", "confidence": "scheduled", "trip_number": "22"}
    assert render("leave_now", attrs) == "Leave now."
    attrs["backup"] = {"trip_number": "35", "departure": "2026-06-21T07:42:00-04:00"}
    assert render("leave_now", attrs) == "Leave now.\n↪️ Backup · 7:42 AM · #35"
    assert not render("leave_now", dict(attrs, confidence="stale"))


def test_arrival_warning_only_on_transition():
    late = {
        "arrive_by": "2026-06-21T08:30:00-04:00",
        "target_status": "late",
        "commute_active": True,
    }
    assert "8:30 AM" in render("arrive_by", late)
    assert not render("arrive_by", late, late)
    assert not render("arrive_by", dict(late, commute_active=False))
    assert not render("arrive_by", dict(late, target_status="on_time"))


def test_platform_alert_and_api_outage():
    attrs = {
        "event_type": "confirmed",
        "commute_active": True,
        "trip_number": "33",
        "platform": "3",
    }
    assert "confirmed on platform 3" in render("platform_update", attrs)
    attrs.update(event_type="changed", previous_platform="2")
    assert "from platform 2 to 3" in render("platform_update", attrs)
    assert not render("platform_update", dict(attrs, commute_active=False))
    assert blueprint("api_health")["triggers"][0]["to"] == ["stale", "offline"]
    assert "five minutes" in render("api_health", {"feeds": {}})


def test_leave_now_lines_and_optional_details():
    trip = {
        "from_stop": "Burlington GO",
        "to_stop": "Union Station GO",
        "trip_number": "1710",
        "leave_by": "2026-12-12T08:08:00-05:00",
        "departure": "2026-12-12T08:42:00-05:00",
        "arrival": "2026-12-12T09:45:00-05:00",
        "door_eta": "2026-12-12T09:55:00-05:00",
        "confidence": "live",
        "backup": {"departure": "2026-12-12T09:12:00-05:00", "trip_number": "1012"},
    }
    assert (
        blueprint("leave_now")["actions"][0]["title"] == "🚆 GO Transit · Time to leave"
    )
    assert render("leave_now", trip).splitlines() == [
        "Leave by 8:08 AM",
        "🚉 Burlington GO · 8:42 AM · #1710",
        "🏙️ Union Station · 9:45 AM",
        "🚶 Final arrival · 9:55 AM",
        "↪️ Backup · 9:12 AM · #1012",
    ]
    trip.update(door_eta=trip["arrival"], backup=None)
    assert len(render("leave_now", trip).splitlines()) == 3
    trip.update(confidence="limited", margin_minutes=-3)
    assert render("leave_now", trip).splitlines()[-2:] == [
        "3 min late",
        "Check current traffic and service updates.",
    ]


def test_midnight_and_noon_use_unambiguous_local_times():
    attrs = {
        "summary": "Leave now.",
        "confidence": "live",
        "trip_number": "1",
        "leave_by": "2026-12-12T23:30:00-05:00",
        "backup": {"trip_number": "2", "departure": "2026-12-13T00:05:00-05:00"},
    }
    assert "12:05 AM tomorrow" in render("leave_now", attrs)
    warning = {
        "target_status": "late",
        "commute_active": True,
        "arrive_by": "2026-12-12T12:30:00-05:00",
    }
    assert "12:30 PM" in render("arrive_by", warning)


def test_station_milestones_are_ordered_and_skip_unused_steps():
    attrs = {
        "from_stop": "Burlington GO",
        "to_stop": "Union Station GO",
        "confidence": "scheduled",
        "trip_number": "1234",
        "leave_by": "2026-06-21T06:08:00-04:00",
        "station_arrival_target": "2026-06-21T06:33:00-04:00",
        "walk_start": "2026-06-21T06:35:00-04:00",
        "platform_by": "2026-06-21T06:39:00-04:00",
        "departure": "2026-06-21T06:41:00-04:00",
        "arrival": "2026-06-21T07:40:00-04:00",
        "parking_minutes": 2,
        "walking_minutes": 4,
        "boarding_minutes": 2,
    }
    assert render("leave_now", attrs).splitlines() == [
        "Leave by 6:08 AM",
        "🅿️ Reach the lot · 6:33 AM",
        "🚶 Start walking · 6:35 AM",
        "⏱️ On the platform · 6:39 AM",
        "🚉 Burlington GO · 6:41 AM · #1234",
        "🏙️ Union Station · 7:40 AM",
    ]
    attrs.update(parking_minutes=0, walking_minutes=0)
    message = render("leave_now", attrs)
    assert "Reach the lot" not in message and "Start walking" not in message
    assert "On the platform" in message


def test_preferred_disruption_transitions_and_routine_leave_deadline():
    attrs = {
        "alerts_enabled": True, "status": "delayed", "delay_minutes": 8,
        "catchable": True, "from_stop": "Union", "to_stop": "Burlington",
        "scheduled_departure": "2026-06-21T16:47:00-04:00",
        "leave_by": "2026-06-21T16:30:00-04:00",
        "backup": {"trip_number": "5", "departure": "2026-06-21T17:15:00-04:00",
                   "leave_by": "2026-06-21T16:58:00-04:00"},
    }
    name = "preferred_disruption"
    message = render(name, attrs)
    assert "4:47 PM is 8 min late" in message and "Backup 5:15 PM (#5)" in message
    assert not render(name, attrs, attrs)
    assert not render(name, dict(attrs, alerts_enabled=False))
    cancelled = dict(attrs, status="cancelled", catchable=False, backup=None)
    assert "cancelled" in render(name, cancelled, attrs)
    assert "Check GO" in render(name, cancelled, attrs)
    assert not render(name, dict(attrs, catchable=False), attrs)
    lost = dict(attrs, catchable=False, leave_by="2026-06-21T16:15:00-04:00")
    assert "no longer reachable" in render(name, lost, attrs)


def test_advance_phone_message_honours_threshold_and_freshness():
    attrs = {
        "advance_minutes": 15, "minutes_until_leave": 12, "confidence": "scheduled",
        "trip_number": "1234", "from_stop": "Burlington", "to_stop": "Union",
        "leave_by": "2026-06-21T06:31:00-04:00", "departure": "2026-06-21T07:12:00-04:00",
    }
    assert render("advance_reminder", attrs) == (
        "Leave in 12 minutes, by 6:31 AM. Burlington to Union at 7:12 AM (#1234)."
    )
    for minutes in (16, 1, 0):
        assert not render("advance_reminder", dict(attrs, minutes_until_leave=minutes))
    assert not render("advance_reminder", dict(attrs, confidence="stale"))


def test_timetable_change_gives_actionable_suggestion_once():
    attrs = {
        "status": "no_match", "alerts_enabled": True,
        "from_stop": "Burlington", "to_stop": "Union",
        "scheduled_departure": "2026-06-21T07:12:00-04:00",
        "suggested_departure": "2026-06-21T07:17:00-04:00",
        "suggested_leave_by": "2026-06-21T06:35:00-04:00",
    }
    message = render("preferred_disruption", attrs)
    assert "Closest option 7:17 AM" in message and "Leave by 6:35 AM" in message
    assert "Save the suggested time" in message
    assert not render("preferred_disruption", attrs, attrs)
    assert "Save the suggested time" not in render(
        "preferred_disruption", dict(attrs, override_today=True)
    )
