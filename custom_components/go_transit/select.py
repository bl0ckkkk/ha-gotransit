"""Pick an alternate train just for today without changing the weekly routine."""

from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN

USUAL = "Usual schedule"


async def async_setup_entry(hass, entry, async_add_entities):
    coords = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([TodaysTrain(coords, entry)])


class TodaysTrain(CoordinatorEntity, SelectEntity):
    _attr_has_entity_name = True
    _attr_name = "Today’s Train"
    _attr_icon = "mdi:train-clock"

    def __init__(self, coords, entry):
        super().__init__(coords["commute"])
        self._departures = coords["departures"]
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})
        self._attr_unique_id = f"{entry.entry_id}_todays_train"

    @property
    def current_option(self):
        return self.coordinator.data["override"] or USUAL

    @property
    def options(self):
        times = set(self.coordinator.data["today_times"])
        if self.current_option != USUAL:
            times.add(self.current_option)
        return [USUAL, *sorted(times)]

    async def async_select_option(self, option):
        if option == self.current_option:
            return
        if option not in self.options:
            raise HomeAssistantError("That departure is no longer available.")
        await self._departures.daily.async_set(
            self.coordinator, train="" if option == USUAL else option
        )
        if self.coordinator.data["preferred"].status == "pending":
            await self._departures.async_request_refresh()
