"""Silence one route's commute notifications for the current local day."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    coords = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([SkipToday(coords, entry)])


class SkipToday(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True
    _attr_name = "Skip Today"
    _attr_icon = "mdi:bell-sleep-outline"

    def __init__(self, coords, entry):
        super().__init__(coords["commute"])
        self._daily = coords["departures"].daily
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})
        self._attr_unique_id = f"{entry.entry_id}_skip_today"

    @property
    def is_on(self):
        return self.coordinator.data["skip_today"]

    async def async_turn_on(self, **kwargs):
        await self._daily.async_set(self.coordinator, skip=True)

    async def async_turn_off(self, **kwargs):
        await self._daily.async_set(self.coordinator, skip=False)
