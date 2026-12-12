"""Route-level regression tests with simulated GO feeds and an isolated HA clock."""

import asyncio
import importlib
import sys
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from tests import fixtures as fx

ROOT = Path(__file__).parents[1] / "custom_components" / "go_transit"
NOW = datetime(2026, 6, 21, 6, 30, tzinfo=timezone(timedelta(hours=-4)))


@pytest.fixture
def route(monkeypatch):
    """Stub the HA event interfaces. Execute the real coordinator and entity code."""

    def stub(name, **attrs):
        module = ModuleType(name)
        vars(module).update(attrs)
        monkeypatch.setitem(sys.modules, name, module)
        return module

    listeners = {}

    def register(key, fn):
        listeners[key] = fn
        return lambda: listeners.pop(key)

    class Coordinator:
        data = None
        last_update_success = True

        def __init__(self, *args, **kwargs):
            self.update_interval = kwargs.get("update_interval")

        def async_set_updated_data(self, data):
            self.data = data

        def async_add_listener(self, fn):
            return register("schedule", fn)

    class Entity:
        available = True

        def __class_getitem__(cls, key):
            return cls

        def __init__(self, coordinator):
            self.coordinator = coordinator

    clock = SimpleNamespace(now=NOW)
    stub("commute_test", __path__=[str(ROOT)])
    stub("homeassistant", __path__=[])
    stub("homeassistant.components", __path__=[])
    stub(
        "homeassistant.components.sensor",
        SensorEntity=object,
        SensorDeviceClass=SimpleNamespace(
            TIMESTAMP="timestamp", DURATION="duration", ENUM="enum"
        ),
    )
    stub("homeassistant.components.binary_sensor", BinarySensorEntity=object)
    stub("homeassistant.config_entries", ConfigEntry=object)
    stub("homeassistant.core", HomeAssistant=object, callback=lambda func: func)
    stub(
        "homeassistant.util",
        dt=SimpleNamespace(
            now=lambda: clock.now, parse_datetime=datetime.fromisoformat
        ),
    )
    stub("homeassistant.helpers", __path__=[])
    stub("homeassistant.helpers.entity", DeviceInfo=dict)
    stub("homeassistant.helpers.entity_platform", AddEntitiesCallback=object)
    stub(
        "homeassistant.helpers.aiohttp_client",
        async_get_clientsession=lambda hass: None,
    )
    stub(
        "homeassistant.helpers.update_coordinator",
        DataUpdateCoordinator=Coordinator,
        CoordinatorEntity=Entity,
        UpdateFailed=RuntimeError,
    )
    stub(
        "homeassistant.helpers.event",
        async_track_time_change=lambda hass, fn, **kw: register("clock", fn),
        async_track_state_change_event=lambda hass, entity, fn: register(entity, fn),
    )
    stub("aiohttp")
    modules = (
        "parsers",
        "commute",
        "coordinator",
        "smart_commute",
        "sensor",
        "binary_sensor",
    )
    try:
        yield SimpleNamespace(
            clock=clock,
            listeners=listeners,
            **{
                name: importlib.import_module(f"commute_test.{name}")
                for name in modules
            },
        )
    finally:
        for name in list(sys.modules):
            if name.startswith("commute_test."):
                del sys.modules[name]


def schedule(route, *others):
    rows = route.parsers.parse_journey(fx.JOURNEY_ALL, direct_line="LW")
    return {"direct_trains": rows + list(others)}


def test_later_express_and_tie(route):
    data = schedule(route)
    first, later = data["direct_trains"]
    later["arrival_datetime"] = "2026-06-21 08:04:00"
    plan = route.commute.plan_commute(data, NOW, 34)
    assert plan.first.number == "1234"
    assert plan.best.number == "1236"
    assert plan.best.leave_by == NOW.replace(hour=7, minute=8)
    assert plan.minutes_until_leave == 38
    assert plan.minutes_saved == 10
    assert plan.summary("Burlington", "Union", NOW.date()) == (
        "Leave by 7:08 AM for the 7:42 AM train #1236 from Burlington. "
        "Arrive at Union at 8:04 AM. Save 10 min over the next train."
    )
    later["arrival_datetime"] = first["arrival_datetime"]
    assert route.commute.plan_commute(data, NOW, 34).best.number == "1234"


@pytest.mark.parametrize(
    "value", ["unknown", "unavailable", None, "nan", "-2", "inf", ""]
)
def test_invalid_reading_uses_fixed_minutes(route, value):
    travel = route.commute.travel_settings({"travel_time_fixed": 16}, value)
    assert travel["travel_source"] == "fixed"
    assert travel["required_minutes"] == 18


def test_direct_train_filter_before_deduplication(route):
    raw = deepcopy(fx.JOURNEY_ALL)
    services = raw["SchJourneys"][0]["Services"]
    for mode, line in [("B", "LW"), ("T", "LE")]:
        service = deepcopy(services[0])
        service["Trips"]["Trip"][0].update(Type=mode, Line=line, Number="ignored")
        services.insert(0, service)
    rows = route.parsers.parse_journey(raw, direct_line="lw")
    assert [row["trip_number"] for row in rows] == ["1234", "1236"]
    assert route.parsers.parse_journey(raw)[0]["trip_number"] == "ignored"


def test_deadline_and_no_match(route):
    data = schedule(route)
    plan = route.commute.plan_commute(data, NOW, 42)
    assert plan.minutes_until_leave == 0
    assert "Leave now" in plan.summary("BU", "UN", NOW.date())
    assert (
        route.commute.plan_commute(data, NOW.replace(second=1), 42).first.number
        == "1236"
    )
    assert route.commute.plan_commute(data, NOW, 73).status == "no_match"
    assert route.commute.plan_commute({}, NOW, 0).status == "unavailable"
    assert (
        route.commute.plan_commute({"service_paused": True}, NOW, 0).status == "paused"
    )


def test_midnight_and_invalid_rows(route):
    data = {
        "direct_trains": [
            {},
            {"trip_number": "1", "departure_datetime": "bad"},
            {
                "trip_number": "2",
                "departure_datetime": "2026-06-22 00:12:00",
                "arrival_datetime": "2026-06-22 01:00:00",
            },
        ]
    }
    now = NOW.replace(hour=23, minute=49)
    plan = route.commute.plan_commute(data, now, 18)
    assert plan.best.leave_by == now.replace(minute=54)
    assert plan.best.arrival.isoformat() == "2026-06-22T01:00:00-04:00"
    assert "12:12 AM tomorrow" in plan.summary("BU", "UN", now.date())


def test_predictions_match_date_and_never_extend_leave_by(route):
    data = schedule(route)
    line = deepcopy(fx.NEXT_SERVICE_NORMAL["NextService"]["Lines"][0])
    feed = {"NextService": {"Lines": [line]}}
    data["boarding_updates"] = route.parsers.boarding_updates(feed)
    assert route.commute.plan_commute(data, NOW, 42).best.arrival_source == "scheduled"
    line.update(
        ScheduledDepartureTime="2026-06-21 07:12:00",
        ComputedDepartureTime="2026-06-21 07:19:00",
    )
    data["boarding_updates"] = route.parsers.boarding_updates(feed)
    plan = route.commute.plan_commute(data, NOW, 42)
    assert plan.best.leave_by == NOW
    assert plan.best.arrival == NOW.replace(hour=8, minute=21)
    assert plan.best.arrival_source == "estimated"
    line["ComputedDepartureTime"] = "2026-06-21 07:11:00"
    data["boarding_updates"] = route.parsers.boarding_updates(feed)
    assert route.commute.plan_commute(data, NOW, 42).first.number == "1236"
    line["IsCancelled"] = True
    data["boarding_updates"] = route.parsers.boarding_updates(feed)
    assert route.commute.plan_commute(data, NOW, 5).first.number == "1236"


def poll(route, exceptions, journey=fx.JOURNEY_ALL):
    coord = route.coordinator.DepartureCoordinator(
        None,
        "test",
        "BU",
        "Burlington",
        "UN",
        "Union",
        "LW",
        "Lakeshore West",
        5,
        "05:00",
        "10:00",
    )
    calls = []

    async def fetch(path):
        calls.append(path)
        if path.startswith("Stop/"):
            return fx.NEXT_SERVICE_NORMAL
        if path.startswith("Schedule/"):
            return journey
        return exceptions

    coord._get = fetch
    coord.data = asyncio.run(coord._async_update_data())
    assert len(calls) == 3
    return coord


@pytest.mark.parametrize(
    "exceptions",
    [
        fx.EXCEPTIONS_CANCELLED,
        fx.EXCEPTIONS_STOP_SKIPPED,
        {"Trip": {"TripNumber": 1234, "Stop": {"Code": "UN", "IsStopping": False}}},
    ],
)
def test_skipped_or_cancelled_at_either_end(route, exceptions):
    coord = poll(route, exceptions)
    assert coord.data["excluded_trips"] == {"1234"}
    assert route.commute.plan_commute(coord.data, NOW, 10).best.number == "1236"


def test_partial_failures_do_not_claim_complete_results(route):
    coord = poll(route, {"Metadata": {"ErrorCode": 403}})
    assert "excluded_trips" not in coord.data
    assert route.commute.plan_commute(coord.data, NOW, 10).status == "ready"
    coord = poll(route, fx.EXCEPTIONS_NONE, {"Metadata": {"ErrorCode": 500}})
    assert route.commute.plan_commute(coord.data, NOW, 10).status == "unavailable"


def test_entities_follow_options_traffic_and_clock_without_polling(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    coord.data["next_departure"]["computed_datetime"] = "2026-06-21 07:12:00"
    states = {"sensor.drive": SimpleNamespace(state="25.2")}
    cleanup = []
    entry = SimpleNamespace(
        entry_id="am",
        title="Morning",
        async_on_unload=cleanup.append,
        data={
            "travel_time_sensor": "",
            "travel_time_fixed": 10,
            "api_key": "synthetic-test-only",
        },
        options={
            "travel_time_sensor": "sensor.drive",
            "travel_time_fixed": 12,
            "parking_minutes": 4,
            "walking_minutes": 3,
            "boarding_minutes": 3,
        },
    )
    coords = dict.fromkeys(
        ("departures", "vehicles", "alerts", "consist", "guarantee"), coord
    )
    hass = SimpleNamespace(states=states, data={"go_transit": {"am": coords}})
    commute = coords["commute"] = route.smart_commute.setup_commute(hass, entry, coord)
    entities = []
    for platform in (route.sensor, route.binary_sensor):
        asyncio.run(platform.async_setup_entry(hass, entry, entities.extend))
    sensors = {entity._attr_unique_id: entity for entity in entities}
    assert len(sensors) == 15
    assert "synthetic-test-only" not in repr(commute.data)
    summary = sensors["am_smart_commute"]
    assert summary.extra_state_attributes["required_minutes"] == 36
    assert sensors["am_minutes_until_leave"].native_value == 6
    assert sensors["am_leave_by"].native_value == NOW.replace(minute=36)
    assert sensors["am_fastest_arrival"].native_value == NOW.replace(hour=8, minute=14)
    assert sensors["am_next_catchable_train"].native_value == NOW.replace(
        hour=7, minute=12
    )
    assert sensors["am_catchable"].is_on
    states["sensor.drive"].state = "35"
    route.listeners["sensor.drive"](None)
    assert not sensors["am_catchable"].is_on
    assert "#1236" in summary.native_value
    states["sensor.drive"].state = "unavailable"
    route.listeners["sensor.drive"](None)
    assert summary.extra_state_attributes["required_minutes"] == 22
    assert summary.extra_state_attributes["travel_source"] == "fixed"
    route.clock.now += timedelta(minutes=1)
    route.listeners["clock"](None)
    assert sensors["am_minutes_until_leave"].native_value == 19
    route.clock.now += timedelta(minutes=4)
    route.listeners["clock"](None)
    assert not sensors["am_leave_by"].available
    assert summary.native_value == "Schedule unavailable"
    assert commute.data["plan"].best is None
    for unsubscribe in cleanup:
        unsubscribe()
    assert not route.listeners
