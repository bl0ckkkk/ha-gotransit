"""Regression tests for safe GO Transit request errors and diagnostic exports."""
import asyncio
import importlib
import json
import sys
from datetime import timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

SYNTHETIC_KEY = "synthetic-metrolinx-test-credential"
ROOT = Path(__file__).parents[1] / "custom_components" / "go_transit"


@pytest.fixture
def integration(monkeypatch):
    """Import the integration modules with only the HA interfaces they use here."""

    def stub(name, **attrs):
        module = ModuleType(name)
        vars(module).update(attrs)
        monkeypatch.setitem(sys.modules, name, module)
        return module

    class ConfigFlow:
        def __init_subclass__(cls, *, domain):
            super().__init_subclass__()

        def async_create_entry(self, **result):
            return result

        def async_show_form(self, **result):
            return result

    class UpdateFailed(RuntimeError):
        pass

    class ClientError(Exception):
        pass

    package = stub("go_privacy_test", __path__=[str(ROOT)])
    dt = stub("homeassistant.util.dt")
    stub("homeassistant", __path__=[])
    entries = stub("homeassistant.config_entries", ConfigFlow=ConfigFlow, ConfigEntry=object, OptionsFlow=object)
    sys.modules["homeassistant"].config_entries = entries
    stub("homeassistant.core", HomeAssistant=object, callback=lambda fn: fn)
    selector = SimpleNamespace(
        TextSelector=lambda config: config, TextSelectorConfig=dict,
        TextSelectorType=SimpleNamespace(PASSWORD="password"),
    )
    stub("homeassistant.helpers", __path__=[], selector=selector)
    stub("homeassistant.helpers.aiohttp_client", async_get_clientsession=lambda hass: None)
    stub("homeassistant.helpers.update_coordinator", DataUpdateCoordinator=object, UpdateFailed=UpdateFailed)
    stub("homeassistant.data_entry_flow", FlowResult=dict)
    stub("homeassistant.util", __path__=[], dt=dt)
    stub("voluptuous", Schema=dict, Required=lambda key: key)
    http = stub("aiohttp", ClientError=ClientError, ClientSession=object, ClientTimeout=dict)
    try:
        yield SimpleNamespace(
            flow=importlib.import_module(f"{package.__name__}.config_flow"),
            coordinator=importlib.import_module(f"{package.__name__}.coordinator"),
            diagnostics=importlib.import_module(f"{package.__name__}.diagnostics"),
            http=http,
        )
    finally:
        for module in list(sys.modules):
            if module.startswith(f"{package.__name__}."):
                del sys.modules[module]


class Session:
    def __init__(self, *, status=200, body="", error=None):
        self.status = status
        self.body = body
        self.error = error

    def get(self, url, *, params, timeout, allow_redirects):
        assert allow_redirects is False
        assert params == {"key": SYNTHETIC_KEY}
        return self

    async def text(self):
        return self.body

    async def __aenter__(self):
        if self.error:
            raise self.error
        return self

    async def __aexit__(self, *args):
        pass


@pytest.mark.parametrize(
    ("status", "body", "incoming_error", "expected"),
    [
        (302, SYNTHETIC_KEY, None, "cannot_connect"),
        (503, SYNTHETIC_KEY, None, "cannot_connect"),
        (200, SYNTHETIC_KEY, None, "cannot_connect"),
        (200, json.dumps({"Metadata": {"ErrorCode": "403", "ErrorMessage": SYNTHETIC_KEY}}), None, "invalid_auth"),
        (200, "", "ClientError", "cannot_connect"),
    ],
)
def test_setup_logs_omit_credentials(integration, monkeypatch, caplog, status, body, incoming_error, expected):
    error = integration.http.ClientError(SYNTHETIC_KEY) if incoming_error else None
    if error:
        class ConnectingSession(Session):
            def get(self, *args, **kwargs):
                raise error
        session = ConnectingSession()
    else:
        session = Session(status=status, body=body)
    monkeypatch.setattr(integration.http, "ClientSession", lambda: session)

    result = asyncio.run(integration.flow.GoTransitConfigFlow().async_step_user({"api_key": SYNTHETIC_KEY}))
    assert result["data_schema"]["api_key"]["type"] == "password"
    assert result["errors"] == {"base": expected}
    assert SYNTHETIC_KEY not in caplog.text


def test_route_creation_saves_buffers_and_legacy_defaults(integration):
    flow = integration.flow.GoTransitConfigFlow()
    flow._stops = {"Burlington": "BU", "Union": "UN"}
    route = {"from_stop": "Burlington", "to_stop": "Union", "parking_minutes": 4}
    data = asyncio.run(flow.async_step_route(route))["data"]
    assert data["parking_minutes"] == 4
    assert data["walking_minutes"] == 0
    assert data["boarding_minutes"] == 2


@pytest.mark.parametrize("transport_error", [False, True])
def test_poll_errors_omit_credentials(integration, transport_error):
    error = integration.http.ClientError(SYNTHETIC_KEY) if transport_error else None
    session = Session(body=SYNTHETIC_KEY, error=error)
    with pytest.raises(integration.coordinator.UpdateFailed) as caught:
        asyncio.run(integration.coordinator._api_get(session, SYNTHETIC_KEY, f"fixture/{SYNTHETIC_KEY}"))
    assert SYNTHETIC_KEY not in str(caught.value)
    assert caught.value.__suppress_context__


def test_diagnostics_only_export_poll_health(integration):
    health = SimpleNamespace(
        last_update_success=False,
        last_successful_request="2026-11-23T07:00:00-05:00",
        last_exception=RuntimeError(SYNTHETIC_KEY),
        update_interval=timedelta(seconds=120),
        _consecutive_failures=1,
        data={"from_stop": "Private station"},
        last_raw={"echo": SYNTHETIC_KEY},
    )
    feeds = ("departures", "vehicles", "alerts", "consist", "guarantee")
    hass = SimpleNamespace(data={"go_transit": {"route": dict.fromkeys(feeds, health)}})
    entry = SimpleNamespace(entry_id="route", data={"api_key": SYNTHETIC_KEY}, options={"route": "Private station"})

    report = asyncio.run(integration.diagnostics.async_get_config_entry_diagnostics(hass, entry))
    expected = {
        "last_update_success": False,
        "last_successful_request": "2026-11-23T07:00:00-05:00",
        "last_error_type": "RuntimeError",
        "update_interval_seconds": 120,
        "consecutive_failures": 1,
    }
    assert report == {"coordinators": {feed: expected.copy() for feed in feeds}}


def test_preferred_picker_fetches_route_schedules_and_preserves_selection(integration, monkeypatch):
    from datetime import datetime
    from tests import fixtures as fx

    flow = integration.flow
    flow.dt_util.now = lambda: datetime(2026, 6, 21, 20)
    calls = []

    async def fetch(key, path):
        assert key == SYNTHETIC_KEY
        calls.append(path)
        return fx.JOURNEY_ALL

    monkeypatch.setattr(flow, "_api_get", fetch)
    settings = {
        "api_key": SYNTHETIC_KEY, "from_stop_code": "BU", "to_stop_code": "UN",
        "line_code": "LW", "commute_start": "05:30", "preferred_train": "06:41",
    }
    assert asyncio.run(flow._departure_choices(settings)) == ["06:41", "07:12", "07:42"]
    assert sorted(calls) == [
        "Schedule/Journey/20260621/BU/UN/0530/40",
        "Schedule/Journey/20260622/BU/UN/0530/40",
    ]
    calls.clear()
    settings.update(line_code="LE", preferred_days=["mon"])
    assert asyncio.run(flow._departure_choices(settings)) == ["06:41"]
    assert calls == ["Schedule/Journey/20260622/BU/UN/0530/40"]


def test_options_round_trip_and_picker_outage(integration, caplog, monkeypatch):
    from datetime import datetime

    flow = integration.flow
    flow.dt_util.now = lambda: datetime(2026, 6, 21, 20)
    flow.vol.Optional = lambda key, **kwargs: key
    flow.vol.All = lambda *validators: validators
    flow.vol.Range = dict
    flow.selector.TextSelectorType.TIME = "time"
    flow.selector.SelectSelectorMode = SimpleNamespace(DROPDOWN="dropdown")
    flow.selector.SelectSelector = lambda config: config
    flow.selector.SelectSelectorConfig = dict
    flow.selector.EntitySelector = lambda config: config
    flow.selector.EntitySelectorConfig = dict
    flow.selector.TimeSelector = lambda: "time"

    async def outage(*args):
        raise RuntimeError(SYNTHETIC_KEY)

    monkeypatch.setattr(flow, "_api_get", outage)
    entry = SimpleNamespace(
        data={"api_key": SYNTHETIC_KEY, "from_stop_code": "BU", "to_stop_code": "UN"},
        options={"preferred_train": "07:12"},
    )
    options = flow.GoTransitOptionsFlow(entry)
    options.async_show_form = options.async_create_entry = lambda **result: result
    caplog.set_level("DEBUG")

    def submit(values=None):
        return asyncio.run(options.async_step_init(values))

    entry.entry_id = "example"
    snapshot = SimpleNamespace(data={"override": "", "preferred": SimpleNamespace(suggestion=None)})
    options.hass = SimpleNamespace(data={"go_transit": {"example": {"commute": snapshot}}})
    schema = submit()["data_schema"]
    picker = schema["preferred_train"]
    assert [opt["value"] for opt in schema["advance_minutes"]["options"]] == ["0", "10", "15", "30"]
    assert picker["custom_value"] and picker["mode"] == "dropdown"
    assert [opt["value"] for opt in picker["options"]] == ["off", "07:12"]
    snapshot.data["preferred"].suggestion = SimpleNamespace(scheduled=datetime(2026, 6, 21, 7, 16))
    assert submit()["data_schema"]["preferred_train"]["options"][-1] == {
        "value": "07:16", "label": "07:16 (suggested)"
    }
    assert entry.options["preferred_train"] == "07:12"
    assert submit({"preferred_train": "07:16"})["data"]["preferred_train"] == "07:16"
    for invalid in ["24:00", "17:60", "08:30:00", "4:30 PM"]:
        assert submit({"preferred_train": invalid})["errors"] == {
            "preferred_train": "invalid_train_time"
        }
    submitted = {"preferred_train": "16:47", "preferred_days": ["thu", "fri"],
                 "preferred_disruptions": True, "preferred_reminders": True,
                 "arrive_by": "19:00", "parking_minutes": 4}
    data = submit(submitted)["data"]
    assert all(data[k] == v for k, v in submitted.items())
    assert submit({"preferred_train": "off"})["data"]["preferred_train"] == ""
    assert SYNTHETIC_KEY not in caplog.text and "api_key" not in data
