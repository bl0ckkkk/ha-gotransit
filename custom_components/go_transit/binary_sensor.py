"""Binary sensor platform for GO Transit — 'catchable' decision sensor."""
from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    BINARY_CATCHABLE,
    DOMAIN,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coords = hass.data[DOMAIN][entry.entry_id]
    args = (coords["commute"], coords["departures"].line_name, entry)
    async_add_entities([
        GoTransitCatchableSensor(*args), GoTransitLeaveNowSensor(*args),
        GoTransitAdvanceSensor(*args),
    ])


class GoTransitCatchableSensor(CoordinatorEntity, BinarySensorEntity):
    """On when you can still make the next train from your boarding platform.

    Compares minutes-until-departure against live travel time (from a HA sensor
    if configured, else a fixed fallback). Cancelled trains stay On so you
    redirect to the next departure."""

    def __init__(self, coordinator, line_name: str, entry: ConfigEntry):
        super().__init__(coordinator)
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{entry.entry_id}_{BINARY_CATCHABLE}"
        self._attr_name = "Catchable"
        self._attr_icon = "mdi:run-fast"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Metrolinx",
            model=line_name or "GO Transit",
        )

    @property
    def is_on(self) -> bool:
        return self.coordinator.data["catchable"]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.coordinator.data["catchable_attributes"]


class GoTransitLeaveNowSensor(CoordinatorEntity, BinarySensorEntity):
    """Signal the last minute before the recommended deadline on commute days."""

    _attr_has_entity_name = True
    _attr_name = "Leave Now"
    _attr_icon = "mdi:run-fast"

    def __init__(self, coordinator, line_name: str, entry: ConfigEntry):
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_leave_now"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Metrolinx",
            model=line_name or "GO Transit",
        )

    @property
    def is_on(self) -> bool:
        return self.coordinator.data["leave_now"]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        plan = data["reminder"]
        return {
            "source": data["reminder_source"],
            "minutes_until_leave": plan.minutes_until_leave,
            "advance_minutes": data["advance_minutes"],
            "summary": data["reminder_summary"],
            "from_stop": data["from_stop"],
            "to_stop": data["to_stop"],
            **data["travel"],
            "margin_minutes": plan.margin,
            "confidence": data["reminder_confidence"],
            "backup": plan.backup.attributes() if plan.backup else None,
            **(plan.best.attributes() if plan.best else {}),
        }


class GoTransitAdvanceSensor(GoTransitLeaveNowSensor):
    """Turn on when the leave deadline crosses the configured lead time."""

    _attr_name = "Advance Reminder"
    _attr_icon = "mdi:bell-clock-outline"

    def __init__(self, coordinator, line_name, entry):
        super().__init__(coordinator, line_name, entry)
        self._attr_unique_id = f"{entry.entry_id}_advance_reminder"

    @property
    def is_on(self):
        return self.coordinator.data["advance_reminder"]
