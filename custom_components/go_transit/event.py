"""Report a platform posting or reassignment for the same upcoming service."""

from typing import ClassVar

from homeassistant.components.event import EventEntity
from homeassistant.core import callback
from homeassistant.helpers.entity import DeviceInfo

from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    coords = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([PlatformUpdate(coords["departures"], coords["commute"], entry)])


class PlatformUpdate(EventEntity):
    _attr_has_entity_name = True
    _attr_name = "Platform Update"
    _attr_icon = "mdi:train"
    _attr_event_types: ClassVar[list[str]] = ["confirmed", "changed"]

    def __init__(self, departures, commute, entry):
        self._departures = departures
        self._commute = commute
        self._attr_unique_id = f"{entry.entry_id}_platform_update"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})
        self._trip = None
        self._platform = None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self._observe()
        self.async_on_remove(self._departures.async_add_listener(self._observe))

    @callback
    def _observe(self):
        data = self._departures.data or {}
        dep = data.get("next_departure") or {}
        number = str(dep.get("trip_number") or "").strip()
        scheduled = dep.get("scheduled_datetime")
        if (
            data.get("service_paused")
            or not self._departures.last_update_success
            or not number
            or not scheduled
            or dep.get("is_cancelled")
            or dep.get("stop_is_cancelled")
            or dep.get("stop_is_stopping") is False
        ):
            return
        platform = str(dep.get("actual_platform") or "").strip()
        identity = (number, scheduled)
        if self._trip != identity:
            # A new trip or restart establishes a baseline, never a reassignment.
            self._trip, self._platform = identity, platform
            return
        if not platform or platform == self._platform:
            return
        previous, self._platform = self._platform, platform
        self._trigger_event(
            "changed" if previous else "confirmed",
            {
                "trip_number": number,
                "platform": platform,
                "previous_platform": previous or None,
                "commute_active": self._commute.data["commute_active"],
            },
        )
        self.async_write_ha_state()
