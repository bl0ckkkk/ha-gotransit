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
            self.refresh = kwargs.get("update_method")

        async def async_refresh(self):
            self.async_set_updated_data(await self.refresh())

        def async_set_updated_data(self, data):
            self.data = data

        def async_add_listener(self, fn):
            return register("schedule", fn)

    class Store:
        def __init__(self, hass, version, key):
            self.storage, self.key = hass.storage, key

        async def async_save(self, values):
            self.storage[self.key] = deepcopy(values)

        async def async_load(self):
            return deepcopy(self.storage.get(self.key))

        async def async_remove(self):
            self.storage.pop(self.key, None)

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
    stub("homeassistant.components.event", EventEntity=object)
    stub("homeassistant.components.switch", SwitchEntity=object)
    stub("homeassistant.components.select", SelectEntity=object)
    stub("homeassistant.exceptions", HomeAssistantError=ValueError)
    stub("homeassistant.helpers.storage", Store=Store)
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
        "preferred",
        "daily",
        "select",
        "switch",
        "sensor",
        "binary_sensor",
        "event",
        "health",
        "const",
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
    assert len(sensors) == 28
    assert sensors["am_preferred_train_status"].native_value == "disabled"
    assert not sensors["am_preferred_train"].available
    assert "synthetic-test-only" not in repr(commute.data)
    summary = sensors["am_smart_commute"]
    assert summary.extra_state_attributes["required_minutes"] == 36
    assert sensors["am_minutes_until_leave"].native_value == 6
    assert sensors["am_leave_by"].native_value == NOW.replace(minute=36)
    assert sensors["am_fastest_arrival"].native_value == NOW.replace(hour=8, minute=14)
    assert sensors["am_next_catchable_train"].native_value == NOW.replace(
        hour=7, minute=12
    )
    reminder = sensors["am_leave_now"].extra_state_attributes
    assert (reminder["from_stop"], reminder["to_stop"]) == ("Burlington", "Union")
    assert reminder["final_leg_source"] == "fixed"
    assert reminder["margin_minutes"] is None
    station = sensors["am_station_arrival_target"]
    assert station.native_value == NOW.replace(hour=7, minute=2)
    assert station.extra_state_attributes["station"] == "Burlington"
    assert reminder["station_arrival_target"] == station.native_value.isoformat()
    assert reminder["walk_start"] == NOW.replace(hour=7, minute=6).isoformat()
    assert reminder["platform_by"] == NOW.replace(hour=7, minute=9).isoformat()
    assert summary.extra_state_attributes["backup"]["station_arrival_target"] == (
        NOW.replace(hour=7, minute=32).isoformat()
    )
    assert sensors["am_catchable"].is_on
    states["sensor.drive"].state = "35"
    route.listeners["sensor.drive"](None)
    assert not sensors["am_catchable"].is_on
    assert "#1236" in summary.native_value
    assert station.native_value == NOW.replace(hour=7, minute=32)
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
    assert not station.available
    assert station.extra_state_attributes == {}
    assert summary.native_value == "Schedule unavailable"
    assert commute.data["plan"].best is None
    for unsubscribe in cleanup:
        unsubscribe()
    assert not route.listeners


def test_arrive_by_is_latest_feasible_and_fastest_remains_independent(route):
    data = schedule(route)
    target = NOW.replace(hour=8, minute=52)
    plan = route.commute.plan_commute(data, NOW, 20, target=target, final_minutes=10)
    assert plan.first.number == plan.fastest.number == "1234"
    assert plan.best.number == "1236"
    assert plan.best.door_eta == target
    assert plan.target_status == "on_time"
    assert plan.margin == 0
    assert plan.minutes_saved == 0
    assert plan.backup is None
    assert "Right on target" in plan.summary("BU", "UN", NOW.date())

    plan = route.commute.plan_commute(data, NOW, 20, target=target, final_minutes=11)
    assert plan.best.number == "1234"
    assert plan.backup.number == "1236"
    assert plan.margin == 27
    data["excluded_trips"] = {"1234"}
    late = route.commute.plan_commute(data, NOW, 20, target=target, final_minutes=11)
    assert late.best.number == "1236"
    assert late.target_status == "late"
    assert late.margin == -1
    assert late.backup is None
    assert "1 min late" in late.summary("BU", "UN", NOW.date())


def test_backup_is_later_and_reachable_not_just_second_row(route):
    data = schedule(route)
    early = data["direct_trains"][0]
    data["direct_trains"].append(dict(early, trip_number="9"))
    assert route.commute.plan_commute(data, NOW, 1).backup.number == "1236"
    data["excluded_trips"] = {"1236"}
    assert route.commute.plan_commute(data, NOW, 1).backup is None


def test_overnight_commute_off_days_and_workday_gate(route):
    settings = {
        **route.const.COMMUTE_DEFAULTS,
        "arrive_by": "01:15:00",
        "workday_sensor": "binary_sensor.workday",
        "commute_days": ["sun"],
    }
    now = NOW.replace(hour=23)

    def window(workday):
        return route.commute.commute_window(now, settings, workday, "21:00", "02:00")

    active, target = window("on")
    assert active and target == NOW.replace(day=22, hour=1, minute=15)
    for reading in ("unavailable", "off", "unknown", None):
        assert not window(reading)[0]
    settings["commute_days"] = ["mon"]
    assert not window("on")[0]
    now = NOW.replace(day=22, hour=0)
    assert window("on") == (True, target)
    now = NOW.replace(day=22, hour=1, minute=16)
    assert window("on") == (False, None)


def test_leave_now_traffic_and_confidence_follow_updates(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    coord.data["boarding_updates"] = {
        ("1234", NOW.date()): {"computed": "2026-06-21 07:12:00"}
    }
    states = {
        "sensor.drive": SimpleNamespace(state="35"),
        "binary_sensor.work": SimpleNamespace(state="on"),
        "sensor.last": SimpleNamespace(state="10"),
    }
    cleanup = []
    entry = SimpleNamespace(
        async_on_unload=cleanup.append,
        data={},
        options={
            "arrive_by": "08:30:00",
            "travel_time_sensor": "sensor.drive",
            "final_leg_sensor": "sensor.last",
            "final_leg_minutes": 20,
            "workday_sensor": "binary_sensor.work",
            "parking_minutes": 4,
        },
    )
    commute = route.smart_commute.setup_commute(
        SimpleNamespace(states=states), entry, coord
    )
    assert commute.data["confidence"] == "live"
    assert commute.data["plan"].margin == 6
    assert commute.data["leave_now"]
    states["binary_sensor.work"].state = "off"
    route.listeners["binary_sensor.work"]()
    assert not commute.data["leave_now"]
    states["binary_sensor.work"].state = "on"
    states["sensor.last"].state = "unknown"
    route.listeners["sensor.last"]()
    assert commute.data["confidence"] == "fallback"
    assert commute.data["plan"].margin == -4
    states["sensor.last"].last_reported = NOW - timedelta(minutes=16)
    route.listeners["clock"]()
    assert commute.data["confidence"] == "stale"
    assert not commute.data["leave_now"]
    states["sensor.last"] = SimpleNamespace(state="10")
    route.clock.now = NOW + timedelta(minutes=1, seconds=1)
    route.listeners["clock"]()
    assert commute.data["plan"].best.number == "1236"
    assert commute.data["confidence"] == "scheduled"
    assert not commute.data["leave_now"]
    del coord.data["excluded_trips"]
    route.listeners["schedule"]()
    assert commute.data["confidence"] == "limited"
    for unsubscribe in cleanup:
        unsubscribe()
    assert not route.listeners


def test_route_health_distinguishes_partial_failure_and_never_exports_key(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    coord.last_successful_request = NOW.isoformat()
    feeds = {"departures": coord}
    assert route.health.health_report(feeds, NOW)[0] == "healthy"
    coord._note_failure()
    coord._note_success()
    state, report = route.health.health_report(feeds, NOW)
    assert state == "degraded"
    assert report["departures"]["failed_requests"] == 1
    assert set(report["departures"]) == {"last_success", "status", "failed_requests"}
    assert route.health.health_report(feeds, NOW + timedelta(minutes=5))[0] == "stale"
    del coord.data["direct_trains"]
    assert route.health.health_report(feeds, NOW)[0] == "offline"
    coord.data["service_paused"] = True
    assert route.health.health_report(feeds, NOW)[0] == "paused"


def test_platform_posts_reassignments_and_trip_rollover(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    event = route.event.PlatformUpdate(
        coord,
        SimpleNamespace(data={"commute_active": True}),
        SimpleNamespace(entry_id="sample"),
    )
    events = []
    event._trigger_event = lambda kind, payload: events.append((kind, payload))
    event.async_write_ha_state = lambda: None
    dep = coord.data["next_departure"]
    for value in (None, "2", "2", "", "2", "3"):
        dep["actual_platform"] = value
        event._observe()
    assert [kind for kind, _ in events] == ["confirmed", "changed"]
    assert events[-1][1]["previous_platform"] == "2"
    dep.update(trip_number="9999", actual_platform="1")
    event._observe()
    dep.update(is_cancelled=True, actual_platform="4")
    event._observe()
    assert len(events) == 2


@pytest.mark.parametrize(
    ("drive", "leave_minute"), [(22, 11), (24.7, 8), (25, 8), (30, 3), (35, 58)]
)
def test_station_target_independent_of_traffic(route, drive, leave_minute):
    data = {
        "direct_trains": [
            {
                "trip_number": "A",
                "departure_datetime": "2026-06-21 06:41:00",
                "arrival_datetime": "2026-06-21 07:40:00",
            }
        ]
    }
    plan = route.commute.plan_commute(
        data,
        NOW.replace(hour=5),
        drive,
        parking_minutes=2,
        walking_minutes=4,
        boarding_minutes=2,
    )
    trip = plan.best
    assert trip.leave_by == NOW.replace(
        hour=5 if drive == 35 else 6, minute=leave_minute
    )
    assert trip.station_arrival_target == NOW.replace(minute=33)
    assert trip.walk_start == NOW.replace(minute=35)
    assert trip.platform_by == NOW.replace(minute=39)
    assert "Reach the lot by 6:33 AM." in plan.summary("BU", "UN", NOW.date())


@pytest.mark.parametrize(
    ("prediction", "station_minute"), [("07:20:00", 4), ("07:11:30", 3)]
)
def test_station_buffer_uses_earlier_of_schedule_or_prediction(
    route, prediction, station_minute
):
    data = schedule(route)
    data["boarding_updates"] = {
        ("1234", NOW.date()): {"computed": f"2026-06-21 {prediction}"}
    }
    plan = route.commute.plan_commute(
        data, NOW, 25, parking_minutes=2, walking_minutes=4, boarding_minutes=2
    )
    assert plan.best.station_arrival_target == NOW.replace(
        hour=7, minute=station_minute
    )
    assert plan.best.leave_by == plan.best.station_arrival_target - timedelta(
        minutes=25
    )


def preferred_route(route, coord, **options):
    entry = SimpleNamespace(
        entry_id="test", title="Route", data={}, async_on_unload=lambda fn: None,
        options={"preferred_train": "07:42", "preferred_reminders": True,
                 "preferred_disruptions": True, "travel_time_fixed": 39, **options},
    )
    hass = SimpleNamespace(states={})
    snapshot = route.smart_commute.setup_commute(hass, entry, coord)
    leave = route.binary_sensor.GoTransitLeaveNowSensor(snapshot, "Line", entry)

    def sensor(key):
        return route.sensor.GoTransitCommuteSensor(snapshot, entry, "Line", key)

    return snapshot, leave, sensor


def test_normal_train_keeps_earlier_smart_recommendation_independent(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    snapshot, leave, sensor = preferred_route(route, coord)
    assert snapshot.data["plan"].best.number == "1234"
    assert snapshot.data["plan"].minutes_until_leave == 1
    assert not leave.is_on
    assert sensor("preferred_train").native_value == NOW.replace(hour=7, minute=42)
    assert sensor("preferred_leave_by").native_value == NOW.replace(hour=7, minute=1)
    assert sensor("leave_by").native_value == NOW.replace(minute=31)
    assert leave.extra_state_attributes["source"] == "preferred"
    assert leave.extra_state_attributes["trip_number"] == "1236"
    assert "#1236" in leave.extra_state_attributes["summary"]
    route.clock.now = NOW.replace(hour=7, minute=0)
    coord.data["updated_at"] = route.clock.now.isoformat()
    route.listeners["clock"]()
    assert leave.is_on
    route.clock.now += timedelta(minutes=1, seconds=1)
    route.listeners["clock"]()
    assert not leave.is_on
    assert not sensor("preferred_leave_by").available
    assert not sensor("preferred_train_status").extra_state_attributes["catchable"]


def test_smart_reminders_still_available_and_preference_can_be_cleared(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    for options in [{"preferred_reminders": False}, {"preferred_train": ""}]:
        _, leave, sensor = preferred_route(route, coord, **options)
        assert leave.is_on
        assert leave.extra_state_attributes["trip_number"] == "1234"
        assert leave.extra_state_attributes["source"] == "smart_commute"
        assert sensor("preferred_train").available == ("preferred_train" not in options)


def test_preferred_live_platform_uses_today_and_keeps_safe_departure(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    coord.data["boarding_updates"] = route.parsers.boarding_updates({"NextService": {"Lines": [
        {"TripNumber": "1236", "ScheduledDepartureTime": "2026-06-21 07:42:00",
         "ComputedDepartureTime": "2026-06-21 07:50:00", "ActualPlatform": " 12 "},
        {"TripNumber": "1236", "ScheduledDepartureTime": "2026-06-22 07:42:00",
         "ActualPlatform": "1", "IsCancelled": True},
    ]}})
    _, leave, sensor = preferred_route(route, coord)
    assert sensor("preferred_train_status").native_value == "delayed"
    assert sensor("preferred_train_platform").native_value == "12"
    assert sensor("preferred_leave_by").native_value == NOW.replace(hour=7, minute=1)
    attrs = sensor("preferred_train_status").extra_state_attributes
    assert attrs["delay_minutes"] == 8 and attrs["alerts_enabled"]
    assert attrs["arrival"].startswith("2026-06-21T08:50")
    assert leave.extra_state_attributes["confidence"] == "live"
    assert sensor("commute_confidence").native_value == "scheduled"
    coord.data["direct_trains"][1]["trip_number"] = "reassigned"
    route.listeners["schedule"]()
    assert sensor("preferred_train_status").native_value == "scheduled"
    assert not sensor("preferred_train_platform").available
    assert leave.extra_state_attributes["trip_number"] == "reassigned"


@pytest.mark.parametrize("exceptions", [fx.EXCEPTIONS_CANCELLED, fx.EXCEPTIONS_STOP_SKIPPED])
def test_cancelled_or_skipped_train_suggests_reachable_backup(route, exceptions):
    coord = poll(route, exceptions)
    snap, leave, sensor = preferred_route(route, coord, preferred_train="07:12")
    assert snap.data["plan"].best.number == "1236"
    assert not leave.is_on and not sensor("preferred_leave_by").available
    status = sensor("preferred_train_status")
    assert status.native_value == "cancelled"
    assert status.extra_state_attributes["backup"]["trip_number"] == "1236"
    assert sensor("preferred_backup_train").native_value == NOW.replace(hour=7, minute=42)
    coord.data["excluded_trips"].add("1236")
    route.listeners["schedule"]()
    assert not sensor("preferred_backup_train").available


@pytest.mark.parametrize("settings", [
    {"preferred_days": ["mon"]}, {"workday_sensor": "binary_sensor.off"},
    {"preferred_days": []}, {"preferred_disruptions": False, "travel_time_fixed": 1},
])
def test_preferred_reminder_and_alert_gates(route, settings):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    _, leave, sensor = preferred_route(route, coord, preferred_train="07:12", **settings)
    assert not leave.is_on
    assert not sensor("preferred_train_status").extra_state_attributes["alerts_enabled"]


def test_preferred_does_not_swap_in_nearest_train_or_rely_on_stale_data(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    _, leave, sensor = preferred_route(route, coord, preferred_train="07:13")
    status = sensor("preferred_train_status")
    assert status.native_value == "no_match"
    assert not leave.is_on and not sensor("preferred_train").available
    assert status.extra_state_attributes["backup"]["trip_number"] == "1236"
    route.clock.now += timedelta(minutes=5)
    route.listeners["clock"]()
    assert status.native_value == "unavailable"
    assert not status.extra_state_attributes["alerts_enabled"]
    coord.data["service_paused"] = True
    route.listeners["schedule"]()
    assert status.native_value == "paused"


def test_evening_and_overnight_match_local_departure_date(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    coord.commute_start, coord.commute_end = "15:00", "20:00"
    route.clock.now = NOW.replace(hour=16, minute=5)
    coord.data.update(updated_at=route.clock.now.isoformat(), direct_trains=[
        {"trip_number": "pm", "departure_datetime": "2026-06-21 16:47:00",
         "arrival_datetime": "2026-06-21 17:52:00"},
    ])
    _, leave, sensor = preferred_route(route, coord, preferred_train="16:47")
    assert leave.is_on and leave.extra_state_attributes["trip_number"] == "pm"
    route.clock.now = NOW.replace(hour=23)
    coord.commute_start, coord.commute_end = "22:00", "02:00"
    coord.data.update(updated_at=route.clock.now.isoformat(), direct_trains=[
        {"trip_number": "night", "departure_datetime": "2026-06-22 00:12:00",
         "arrival_datetime": "2026-06-22 01:10:00"},
    ])
    _, leave, sensor = preferred_route(
        route, coord, preferred_train="00:12", preferred_days=["mon"]
    )
    assert leave.is_on and sensor("preferred_train").native_value.day == 22


def test_focused_lookup_beyond_cap_preserves_smart_list_and_checks_stops(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    coord.max_departures = 1
    coord.preferred_train = "07:42"
    paths = []
    short = deepcopy(fx.JOURNEY_ALL)
    short["SchJourneys"][0]["Services"].pop()

    async def fetch(path):
        paths.append(path)
        if path.startswith("Stop/"):
            return fx.NEXT_SERVICE_NORMAL
        if path.startswith("ServiceUpdate/"):
            return {"Trip": {"TripNumber": "1236", "Stop": {"Code": "UN", "IsStopping": False}}}
        if "/0711/" in path:
            return fx.JOURNEY_ALL
        return short

    coord._get = fetch
    coord.data = asyncio.run(coord._async_update_data())
    assert paths[2] == "Schedule/Journey/20260621/BU/UN/0711/40"
    assert len(coord.data["direct_trains"]) == len(coord.data["departures"]) == 1
    assert len(coord.data["preferred_rows"]) == 2
    snapshot, _, sensor = preferred_route(route, coord)
    assert sensor("preferred_train_status").native_value == "cancelled"
    assert snapshot.data["plan"].best.number == "1234"
    assert not snapshot.data["plan"].backup
    paths.clear()
    coord.preferred_train = "07:12"
    asyncio.run(coord._async_update_data())
    assert len(paths) == 3


def test_wait_for_window_and_isolate_focused_schedule_failure(route, caplog):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    coord.preferred_train = "09:30"
    coord.commute_start = "07:00"
    original_fetch = coord._get
    paths = []

    async def fetch(path):
        paths.append(path)
        if "/0859/" in path:
            raise RuntimeError("synthetic-secret")
        return await original_fetch(path)

    coord._get = fetch
    coord.data = asyncio.run(coord._async_update_data())
    snapshot, leave, sensor = preferred_route(route, coord, preferred_train="09:30")
    status = sensor("preferred_train_status")
    assert len(paths) == 3 and status.native_value == "pending"
    coord.commute_start = "06:30"
    route.listeners["clock"]()
    assert not status.extra_state_attributes["alerts_enabled"]
    coord.data = asyncio.run(coord._async_update_data())
    route.listeners["schedule"]()
    assert len(paths) == 7 and status.native_value == "unavailable"
    assert not leave.is_on and not status.extra_state_attributes["alerts_enabled"]
    assert snapshot.data["plan"].best.number == "1234"
    assert "synthetic-secret" not in caplog.text


def test_missed_departure_does_not_trigger_another_leave_alert(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    snapshot, leave, sensor = preferred_route(
        route, coord, preferred_train="07:12", travel_time_fixed=26
    )
    route.clock.now = NOW.replace(hour=7, minute=13)
    coord.data.update(updated_at=route.clock.now.isoformat())
    coord.data["direct_trains"].pop(0)
    route.listeners["schedule"]()
    assert snapshot.data["plan"].minutes_until_leave == 1
    assert sensor("preferred_train_status").native_value == "missed"
    assert not leave.is_on
    assert sensor("preferred_backup_train").native_value == NOW.replace(hour=7, minute=42)


async def controls(route, coord, **options):
    entry = SimpleNamespace(entry_id="morning", title="Morning")
    hass = SimpleNamespace(storage={}, data={"go_transit": {}})
    coord.daily = route.daily.DailyChoices(hass, entry.entry_id)
    await coord.daily.async_load()
    snapshot, leave, sensor = preferred_route(route, coord, **options)
    hass.data["go_transit"][entry.entry_id] = {"commute": snapshot, "departures": coord}
    entities = []
    for platform in (route.select, route.switch):
        await platform.async_setup_entry(hass, entry, entities.extend)
    return hass, snapshot, leave, sensor, *entities


def test_daily_choices_recompute_immediately_survive_restart_and_expire(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)

    async def scenario():
        hass, snapshot, leave, sensor, picker, skip = await controls(route, coord, advance_minutes="15")
        assert picker.options == ["Usual schedule", "07:12", "07:42"]
        assert not skip.is_on and not leave.is_on
        await picker.async_select_option("07:12")
        assert leave.is_on and leave.extra_state_attributes["source"] == "override"
        assert sensor("preferred_train").native_value.minute == 12
        await skip.async_turn_on()
        assert skip.is_on and not leave.is_on and not snapshot.data["commute_active"]
        assert not snapshot.data["preferred_alerts"] and not snapshot.data["advance_reminder"]
        assert snapshot.data["plan"].best.number == "1234"
        assert picker.current_option == "07:12"
        other = route.daily.DailyChoices(hass, "evening")
        await other.async_load()
        assert other.today(NOW) == {}
        restarted = route.daily.DailyChoices(hass, "morning")
        await restarted.async_load()
        assert restarted.today(NOW) == {"date": "2026-06-21", "train": "07:12", "skip": True}
        assert restarted.today(NOW.replace(day=22)) == {}
        await skip.async_turn_off()
        assert leave.is_on
        await picker.async_select_option("Usual schedule")
        assert not leave.is_on and leave.extra_state_attributes["source"] == "preferred"
        await picker.async_select_option("07:12")
        await skip.async_turn_on()
        route.clock.now = NOW.replace(day=22, hour=0, minute=0)
        route.listeners["clock"]()
        assert not skip.is_on and picker.current_option == "Usual schedule"
        assert snapshot.data["preferred"].scheduled == route.clock.now.replace(hour=7, minute=42)

    asyncio.run(scenario())


def test_daily_train_beyond_window_honours_skip_and_filters_cancellations(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    coord.commute_end = "06:00"
    coord.data["excluded_trips"] = {"1236"}

    async def scenario():
        _, _, leave, _, picker, skip = await controls(route, coord, preferred_reminders=False)
        assert not leave.is_on
        assert picker.options == ["Usual schedule", "07:12"]
        with pytest.raises(ValueError):
            await picker.async_select_option("07:42")
        await picker.async_select_option("07:12")
        assert leave.is_on and leave.extra_state_attributes["trip_number"] == "1234"
        await skip.async_turn_on()
        assert not leave.is_on
        coord.data["excluded_trips"].add("1234")
        route.listeners["schedule"]()
        await skip.async_turn_off()
        assert not leave.is_on
        assert picker.current_option == "07:12"
        await picker.async_select_option("Usual schedule")
        assert picker.options == ["Usual schedule"]

    asyncio.run(scenario())


@pytest.mark.parametrize("lead", [0, 10, 15, 30])
def test_advance_window_tracks_traffic_and_never_overlaps_leave_now(route, lead):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    snapshot, leave, _ = preferred_route(
        route, coord, advance_minutes=str(lead), travel_time_fixed=40
    )
    advance = route.binary_sensor.GoTransitAdvanceSensor(
        snapshot, "Line", SimpleNamespace(entry_id="am", title="am")
    )
    for remaining in [31, 30, 15, 10, 2, 1, 0]:
        route.clock.now = NOW.replace(hour=7, minute=0) - timedelta(minutes=remaining)
        coord.data["updated_at"] = route.clock.now.isoformat()
        route.listeners["clock"]()
        assert advance.is_on == (1 < remaining <= lead)
        assert leave.is_on == (remaining <= 1)
        assert advance.extra_state_attributes["trip_number"] == "1236"
        assert advance.extra_state_attributes["minutes_until_leave"] == remaining


def test_skip_silences_smart_and_advance_without_disabling_data(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)

    async def scenario():
        _, snap, _, _, _, skip = await controls(
            route, coord, preferred_train="", advance_minutes="15", travel_time_fixed=26
        )
        assert snap.data["advance_reminder"] and snap.data["commute_active"]
        await skip.async_turn_on()
        assert not snap.data["advance_reminder"] and not snap.data["commute_active"]
        assert snap.data["plan"].best
        await skip.async_turn_off()
        assert snap.data["advance_reminder"]
        route.clock.now += timedelta(minutes=5)
        route.listeners["clock"]()
        assert not snap.data["advance_reminder"]

    asyncio.run(scenario())


def test_schedule_change_suggests_nearest_reachable_service_without_saving(route):
    coord = poll(route, fx.EXCEPTIONS_NONE)
    snapshot, leave, sensor = preferred_route(route, coord, preferred_train="07:19")
    status = sensor("preferred_train_status")
    assert status.native_value == "no_match" and not leave.is_on
    assert status.extra_state_attributes["suggested_departure"].startswith("2026-06-21T07:12")
    assert snapshot.data["preferred"].scheduled == NOW.replace(hour=7, minute=19)
    coord.data["excluded_trips"] = {"1234"}
    route.listeners["schedule"]()
    assert status.extra_state_attributes["suggested_departure"].startswith("2026-06-21T07:42")
    coord.data["direct_trains"][1]["departure_datetime"] = "2026-06-21 07:52:00"
    route.listeners["schedule"]()
    assert not status.extra_state_attributes["suggested_departure"]
    coord.data["direct_trains"][1]["departure_datetime"] = "2026-06-21 07:19:00"
    route.listeners["schedule"]()
    assert status.native_value == "scheduled" and not status.extra_state_attributes["suggested_departure"]
