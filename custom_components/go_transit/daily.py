"""Short-lived route controls, independent of recurring config entry options."""

from __future__ import annotations

import asyncio

from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN


class DailyChoices:
    """A local-date check expires both controls even across a restart."""

    def __init__(self, hass, entry_id):
        self.store = Store(hass, 1, f"{DOMAIN}.{entry_id}.daily")
        self._lock = asyncio.Lock()
        self._values = {}

    async def async_load(self):
        self._values = await self.store.async_load() or {}

    def today(self, now):
        if self._values.get("date") != now.date().isoformat():
            return {}
        return self._values

    async def async_set(self, commute, **changes):
        async with self._lock:
            now = dt_util.now()
            values = {**self.today(now), **changes, "date": now.date().isoformat()}
            await self.store.async_save(values)
            self._values = values
            # Recompute immediately from the route snapshot without reloading HA.
            await commute.async_refresh()
