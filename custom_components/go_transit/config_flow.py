"""Config flow for GO Transit integration.

Step 1 — api_key  : Validate key, fetch live stops + lines
Step 2 — route    : Dynamic dropdowns + commute window
Options flow      : Adjust schedule, travel and boarding settings post-setup
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
import json
import re
import logging
from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector
from homeassistant.util import dt as dt_util

from . import parsers
from .const import (
    BASE_URL,
    BUFFER_DEFAULTS,
    COMMUTE_DEFAULTS,
    CONF_API_KEY,
    CONF_COMMUTE_END,
    CONF_COMMUTE_START,
    CONF_FROM_STOP,
    CONF_FROM_STOP_CODE,
    CONF_LINE_CODE,
    CONF_LINE_NAME,
    CONF_MAX_DEPARTURES,
    CONF_SERVICE_END,
    CONF_SERVICE_START,
    CONF_TO_STOP,
    CONF_TO_STOP_CODE,
    CONF_TRAVEL_TIME_FIXED,
    CONF_TRAVEL_TIME_SENSOR,
    DEFAULT_COMMUTE_END,
    DEFAULT_COMMUTE_START,
    DEFAULT_SERVICE_END,
    DEFAULT_SERVICE_START,
    DEFAULT_TRAVEL_TIME_FIXED,
    DOMAIN,
    PREFERRED_DEFAULTS,
    WEEKDAYS,
)

_LOGGER = logging.getLogger(__name__)


class _AuthError(Exception):
    """API rejected the key (HTTP 401/403 or Metadata error code)."""


class _ApiError(Exception):
    """API reachable but returned an error or unexpected shape."""


async def _api_get(api_key: str, path: str) -> Any:
    url = f"{BASE_URL}/{path}"
    async with aiohttp.ClientSession() as session, session.get(
        url, params={"key": api_key}, timeout=aiohttp.ClientTimeout(total=15),
        allow_redirects=False,
    ) as resp:
        # Auth failures come back as 401/403
        if resp.status in (401, 403):
            raise _AuthError(f"HTTP {resp.status}")
        if resp.status != 200:
            raise _ApiError(f"HTTP {resp.status}")
        try:
            data = json.loads(await resp.text())
        except (ValueError, TypeError):
            raise _ApiError("Invalid JSON response") from None
        # The API reports errors inside Metadata.ErrorCode even on HTTP 200
        meta = data.get("Metadata", {}) if isinstance(data, dict) else {}
        code = str(meta.get("ErrorCode", "200"))
        if code in ("401", "403"):
            raise _AuthError(f"API error code {code}")
        if code == "404":
            raise _ApiError("API error code 404")
        return data


async def _fetch_stops(api_key: str) -> dict[str, str]:
    """Fetch stops, keeping only train-served stations.

    Stop/All returns hundreds of bus stops mixed with rail stations. We keep
    only LocationType values mentioning "Train" (e.g. "Train Station",
    "Train & Bus Station") so the dropdown stays to the ~70 GO rail stops."""
    data = await _api_get(api_key, "Stop/All")
    stations = data.get("Stations", {}).get("Station", [])
    if isinstance(stations, dict):
        stations = [stations]
    result = {}
    for s in stations:
        name = s.get("LocationName", "").strip()
        code = s.get("LocationCode", "").strip()
        loc_type = str(s.get("LocationType", ""))
        if name and code and "train" in loc_type.lower():
            result[name] = code
    # Fallback: if filtering removed everything (API shape changed), keep all
    if not result:
        for s in stations:
            name = s.get("LocationName", "").strip()
            code = s.get("LocationCode", "").strip()
            if name and code:
                result[name] = code
    return dict(sorted(result.items()))


async def _fetch_lines(api_key: str) -> dict[str, str]:
    today = dt_util.now().strftime("%Y%m%d")
    data = await _api_get(api_key, f"Schedule/Line/All/{today}")
    lines = data.get("AllLines", {}).get("Line", [])
    if isinstance(lines, dict):
        lines = [lines]
    result = {}
    for line in lines:
        if not line.get("IsTrain", False):
            continue
        name = line.get("Name", "").strip()
        code = line.get("Code", "").strip()
        if name and code:
            result[name] = code
    return dict(sorted(result.items()))


def _buffer_fields(settings):
    """Use identical limits and defaults in setup and route options."""
    return {
        vol.Optional(key, default=settings.get(key, default)): vol.All(
            int, vol.Range(min=0, max=120)
        )
        for key, default in BUFFER_DEFAULTS.items()
    }


def _commute_fields(settings):
    """Suggested values allow clearing a previously saved optional input."""
    def optional(key):
        hint = {"suggested_value": settings[key]} if settings.get(key) else {}
        return vol.Optional(key, description=hint)

    return {
        optional("arrive_by"): selector.TimeSelector(),
        vol.Optional("final_leg_minutes", default=settings.get("final_leg_minutes", 0)):
            vol.All(int, vol.Range(min=0, max=240)),
        optional("final_leg_sensor"): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="sensor")
        ),
        vol.Optional("commute_days", default=settings.get("commute_days", list(WEEKDAYS))):
            selector.SelectSelector(selector.SelectSelectorConfig(
                options=[{"value": day, "label": day.title()} for day in WEEKDAYS],
                multiple=True,
            )),
        optional("workday_sensor"): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="binary_sensor")
        ),
    }


def _commute_options(user_input):
    return {key: user_input.get(key, default) for key, default in COMMUTE_DEFAULTS.items()}


class GoTransitConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._api_key: str = ""
        self._stops: dict[str, str] = {}
        self._lines: dict[str, str] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            try:
                stops = await _fetch_stops(api_key)
                # Lines are optional — a failure here must NOT block setup
                try:
                    lines = await _fetch_lines(api_key)
                except Exception:  # noqa: BLE001
                    _LOGGER.warning("Could not fetch lines; continuing without line filter")
                    lines = {}
                if not stops:
                    errors["base"] = "no_stops"
                else:
                    self._api_key = api_key
                    self._stops = stops
                    self._lines = lines
                    return await self.async_step_route()
            except _AuthError as err:
                _LOGGER.warning("GO Transit API rejected the key: %s", err)
                errors["base"] = "invalid_auth"
            except _ApiError as err:
                _LOGGER.warning("GO Transit API setup request failed: %s", err)
                errors["base"] = "cannot_connect"
            except Exception as err:  # noqa: BLE001
                # Transport and parsing errors can contain the credential-bearing URL.
                _LOGGER.warning("GO Transit API setup request failed (%s)", type(err).__name__)
                errors["base"] = "cannot_connect"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_API_KEY): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
            }),
            errors=errors,
            description_placeholders={
                "register_url": "https://api.openmetrolinx.com/OpenDataAPI/Help/Registration/en"
            },
        )

    async def async_step_route(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        stop_names = list(self._stops.keys())
        line_names = list(self._lines.keys()) if self._lines else []

        if user_input is not None:
            from_name = user_input[CONF_FROM_STOP]
            to_name = user_input[CONF_TO_STOP]

            if from_name == to_name:
                errors["base"] = "same_stop"
            else:
                line_name = user_input.get(CONF_LINE_CODE, "")
                line_code = self._lines.get(line_name, "")
                title = f"GO — {from_name} \u2192 {to_name}"
                if line_name:
                    title += f" ({line_name})"
                return self.async_create_entry(
                    title=title,
                    data={
                        CONF_API_KEY: self._api_key,
                        CONF_FROM_STOP: from_name,
                        CONF_FROM_STOP_CODE: self._stops[from_name],
                        CONF_TO_STOP: to_name,
                        CONF_TO_STOP_CODE: self._stops[to_name],
                        CONF_LINE_CODE: line_code,
                        CONF_LINE_NAME: line_name,
                        CONF_MAX_DEPARTURES: user_input.get(CONF_MAX_DEPARTURES, 5),
                        CONF_COMMUTE_START: user_input.get(CONF_COMMUTE_START, DEFAULT_COMMUTE_START),
                        CONF_COMMUTE_END: user_input.get(CONF_COMMUTE_END, DEFAULT_COMMUTE_END),
                        CONF_TRAVEL_TIME_SENSOR: user_input.get(CONF_TRAVEL_TIME_SENSOR, "").strip(),
                        CONF_TRAVEL_TIME_FIXED: user_input.get(CONF_TRAVEL_TIME_FIXED, DEFAULT_TRAVEL_TIME_FIXED),
                        **{key: user_input.get(key, default) for key, default in BUFFER_DEFAULTS.items()},
                        **_commute_options(user_input),
                        CONF_SERVICE_START: user_input.get(CONF_SERVICE_START, DEFAULT_SERVICE_START),
                        CONF_SERVICE_END: user_input.get(CONF_SERVICE_END, DEFAULT_SERVICE_END),
                    },
                )

        # Searchable dropdown. A raw vol.In() with ~70 stops renders as a huge
        # native picker that can crash the HA mobile app; SelectSelector gives a
        # proper searchable list instead.
        stop_selector = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=stop_names,
                mode=selector.SelectSelectorMode.DROPDOWN,
                custom_value=False,
            )
        )
        schema_dict: dict = {
            vol.Required(CONF_FROM_STOP): stop_selector,
            vol.Required(CONF_TO_STOP): stop_selector,
        }
        if line_names:
            schema_dict[vol.Optional(CONF_LINE_CODE)] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=line_names,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                    custom_value=False,
                )
            )
        schema_dict.update({
            vol.Optional(CONF_MAX_DEPARTURES, default=5): vol.All(int, vol.Range(min=1, max=10)),
            vol.Optional(CONF_COMMUTE_START, default=DEFAULT_COMMUTE_START): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.TIME)),
            vol.Optional(CONF_COMMUTE_END, default=DEFAULT_COMMUTE_END): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.TIME)),
            vol.Optional(CONF_TRAVEL_TIME_SENSOR, default=""): str,
            vol.Optional(CONF_TRAVEL_TIME_FIXED, default=DEFAULT_TRAVEL_TIME_FIXED): vol.All(int, vol.Range(min=0, max=120)),
            **_buffer_fields({}),
            **_commute_fields({}),
            vol.Optional(CONF_SERVICE_START, default=DEFAULT_SERVICE_START): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.TIME)),
            vol.Optional(CONF_SERVICE_END, default=DEFAULT_SERVICE_END): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.TIME)),
        })

        return self.async_show_form(
            step_id="route",
            data_schema=vol.Schema(schema_dict),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return GoTransitOptionsFlow(config_entry)


async def _departure_choices(settings):
    """Sample the route at commute start so the picker also works after work."""
    days = settings.get("preferred_days", settings.get("commute_days", WEEKDAYS))
    now = dt_util.now()
    # Sample a weekday and a weekend day when both are enabled. Opening the
    # options on Sunday should still offer Monday's rush-hour trains.
    samples = {}
    for offset in range(7):
        day = now.date() + timedelta(days=offset)
        if WEEKDAYS[day.weekday()] in days:
            samples.setdefault(day.weekday() >= 5, day)
    start = settings.get(CONF_COMMUTE_START, DEFAULT_COMMUTE_START)
    times = set()
    if settings.get("preferred_train"):
        times.add(settings["preferred_train"])

    async def sample(day):
        try:
            async with asyncio.timeout(8):
                raw = await _api_get(
                    settings[CONF_API_KEY],
                    f"Schedule/Journey/{day:%Y%m%d}/{settings[CONF_FROM_STOP_CODE]}"
                    f"/{settings[CONF_TO_STOP_CODE]}/{start.replace(':', '')[:4]}/40",
                )
                rows = parsers.parse_journey(raw, direct_line=settings.get(CONF_LINE_CODE, ""))
                times.update(row["departure_time"] for row in rows if row["departure_time"])
        except Exception as err:
            # Keep every route setting editable during a timetable outage.
            _LOGGER.debug("Preferred timetable unavailable (%s)", type(err).__name__)

    await asyncio.gather(*(sample(day) for day in samples.values()))
    return sorted(times)


def _preferred_fields(settings, times, suggestion=None):
    days = settings.get("preferred_days", settings.get("commute_days", list(WEEKDAYS)))
    return {
        vol.Optional("preferred_train", default=settings.get("preferred_train") or "off"):
            selector.SelectSelector(selector.SelectSelectorConfig(
                options=[{"value": "off", "label": "No preference"}]
                + [{"value": clock, "label": f"{clock} (suggested)" if clock == suggestion else clock}
                   for clock in times],
                mode=selector.SelectSelectorMode.DROPDOWN,
                custom_value=True,
            )),
        vol.Optional("preferred_days", default=days):
            selector.SelectSelector(selector.SelectSelectorConfig(
                options=[{"value": day, "label": day.title()} for day in WEEKDAYS],
                multiple=True,
            )),
        vol.Optional("preferred_reminders", default=settings.get("preferred_reminders", False)): bool,
        vol.Optional("preferred_disruptions", default=settings.get("preferred_disruptions", False)): bool,
        vol.Optional("advance_minutes", default=settings.get("advance_minutes", "0")):
            selector.SelectSelector(selector.SelectSelectorConfig(
                options=[{"value": "0", "label": "Off"}]
                + [{"value": str(n), "label": f"{n} minutes"} for n in (10, 15, 30)],
                mode=selector.SelectSelectorMode.DROPDOWN,
            )),
    }


class GoTransitOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._config_entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._config_entry.data
        opts = self._config_entry.options
        errors = {}
        if user_input is not None:
            clock = (user_input.get("preferred_train") or "").strip()
            if clock and clock != "off" and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", clock):
                errors["preferred_train"] = "invalid_train_time"
            else:
                preferred = {**PREFERRED_DEFAULTS, **user_input}
                preferred["preferred_train"] = "" if clock == "off" else clock
                return self.async_create_entry(
                    title="", data={**preferred, **_commute_options(user_input)}
                )

        settings = {**data, **opts, **(user_input or {})}
        times = await _departure_choices({**data, **opts})
        suggestion = None
        route = self.hass.data.get(DOMAIN, {}).get(self._config_entry.entry_id, {})
        if route and not route["commute"].data["override"]:
            candidate = route["commute"].data["preferred"].suggestion
            if candidate:
                suggestion = candidate.scheduled.strftime("%H:%M")
                times = sorted({*times, suggestion})
        if errors:
            opts = settings

        return self.async_show_form(
            step_id="init",
            errors=errors,
            data_schema=vol.Schema({
                vol.Optional(
                    CONF_MAX_DEPARTURES,
                    default=opts.get(CONF_MAX_DEPARTURES, data.get(CONF_MAX_DEPARTURES, 5)),
                ): vol.All(int, vol.Range(min=1, max=10)),
                vol.Optional(
                    CONF_COMMUTE_START,
                    default=opts.get(CONF_COMMUTE_START, data.get(CONF_COMMUTE_START, DEFAULT_COMMUTE_START)),
                ): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.TIME)),
                vol.Optional(
                    CONF_COMMUTE_END,
                    default=opts.get(CONF_COMMUTE_END, data.get(CONF_COMMUTE_END, DEFAULT_COMMUTE_END)),
                ): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.TIME)),
                vol.Optional(
                    CONF_TRAVEL_TIME_SENSOR,
                    default=opts.get(CONF_TRAVEL_TIME_SENSOR, data.get(CONF_TRAVEL_TIME_SENSOR, "")),
                ): str,
                vol.Optional(
                    CONF_TRAVEL_TIME_FIXED,
                    default=opts.get(CONF_TRAVEL_TIME_FIXED, data.get(CONF_TRAVEL_TIME_FIXED, DEFAULT_TRAVEL_TIME_FIXED)),
                ): vol.All(int, vol.Range(min=0, max=120)),
                **_buffer_fields({**data, **opts}),
                **_commute_fields(settings),
                **_preferred_fields(settings, times, suggestion),
                vol.Optional(
                    CONF_SERVICE_START,
                    default=opts.get(CONF_SERVICE_START, data.get(CONF_SERVICE_START, DEFAULT_SERVICE_START)),
                ): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.TIME)),
                vol.Optional(
                    CONF_SERVICE_END,
                    default=opts.get(CONF_SERVICE_END, data.get(CONF_SERVICE_END, DEFAULT_SERVICE_END)),
                ): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.TIME)),
            }),
        )
