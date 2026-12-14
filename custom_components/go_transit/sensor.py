"""Sensor platform for GO Transit integration."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, ClassVar

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    SENSOR_ALERTS,
    SENSOR_CONSIST,
    SENSOR_DELAY,
    SENSOR_DEPARTURES,
    SENSOR_GUARANTEE,
    SENSOR_NEXT_DEPARTURE,
    SENSOR_PLATFORM,
    SENSOR_STATUS,
    SENSOR_VEHICLE_POSITION,
)
from .coordinator import (
    AlertCoordinator,
    ConsistCoordinator,
    DepartureCoordinator,
    GuaranteeCoordinator,
    VehicleCoordinator,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coords = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        GoTransitNextDepartureSensor(coords["departures"], entry),
        GoTransitPlatformSensor(coords["departures"], entry),
        GoTransitStatusSensor(coords["departures"], entry),
        GoTransitDelaySensor(coords["departures"], entry),
        GoTransitDeparturesSensor(coords["departures"], entry),
        GoTransitVehiclePositionSensor(coords["vehicles"], entry),
        GoTransitAlertsSensor(coords["alerts"], entry),
        GoTransitConsistSensor(coords["consist"], coords["vehicles"], entry),
        GoTransitGuaranteeSensor(coords["guarantee"], entry),
        *(GoTransitCommuteSensor(coords["commute"], entry, coords["departures"].line_name, key)
          for key in COMMUTE_SENSORS),
    ])


def _device(entry: ConfigEntry, line_name: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="Metrolinx",
        model=line_name or "GO Transit",
    )


COMMUTE_SENSORS = {
    "preferred_train": ("Preferred Train", "mdi:train"),
    "preferred_train_status": ("Preferred Train Status", "mdi:train-alert"),
    "preferred_train_platform": ("Preferred Train Platform", "mdi:sign-direction"),
    "preferred_leave_by": ("Preferred Leave By", "mdi:clock-start"),
    "preferred_backup_train": ("Preferred Backup Train", "mdi:train-variant"),
    "smart_commute": ("Smart Commute", "mdi:transit-connection-variant"),
    "leave_by": ("Leave By", "mdi:clock-start"),
    "station_arrival_target": ("Station Arrival Target", "mdi:train-clock"),
    "minutes_until_leave": ("Minutes Until Leave", "mdi:timer-outline"),
    "next_catchable_train": ("Next Catchable Train", "mdi:train"),
    "fastest_arrival": ("Fastest Arrival", "mdi:clock-check-outline"),
    "arrive_by": ("Arrive By", "mdi:bullseye-arrow"),
    "door_to_door_eta": ("Door-to-Door ETA", "mdi:map-clock-outline"),
    "backup_train": ("Backup Train", "mdi:train-variant"),
    "commute_confidence": ("Commute Confidence", "mdi:signal"),
    "api_health": ("API Health", "mdi:cloud-check-outline"),
}


class GoTransitCommuteSensor(CoordinatorEntity, SensorEntity):
    """A human-readable recommendation plus typed automation sensors."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, entry: ConfigEntry, line_name: str, key: str):
        super().__init__(coordinator)
        self._key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_name, self._attr_icon = COMMUTE_SENSORS[key]
        self._attr_device_info = _device(entry, line_name)
        if key == "minutes_until_leave":
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_native_unit_of_measurement = "min"
        elif key not in (
            "smart_commute", "api_health", "commute_confidence",
            "preferred_train_status", "preferred_train_platform",
        ):
            self._attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self):
        data = self.coordinator.data
        plan = data["plan"]
        pref = data["preferred"]
        return {
            "preferred_train": pref.train.scheduled if pref.train else None,
            "preferred_train_status": pref.status,
            "preferred_train_platform": pref.platform,
            "preferred_leave_by": pref.train.leave_by if data["preferred_catchable"] else None,
            "preferred_backup_train": pref.backup.departure if pref.backup else None,
            "smart_commute": data["summary"],
            "leave_by": plan.best.leave_by if plan.best else None,
            "station_arrival_target": plan.best.station_arrival_target if plan.best else None,
            "minutes_until_leave": plan.minutes_until_leave,
            "next_catchable_train": plan.first.departure if plan.first else None,
            "fastest_arrival": plan.fastest.arrival if plan.fastest else None,
            "backup_train": plan.backup.departure if plan.backup else None,
            "arrive_by": plan.target,
            "door_to_door_eta": plan.best.door_eta if plan.best else None,
            "commute_confidence": data["confidence"],
            "api_health": data["api_health"],
        }[self._key]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        plan = data["plan"]
        if self._key.startswith("preferred_"):
            pref = data["preferred"]
            if self._key == "preferred_backup_train":
                return pref.backup.attributes() if pref.backup else {}
            return {
                "from_stop": data["from_stop"],
                "to_stop": data["to_stop"],
                "scheduled_departure": pref.scheduled.isoformat() if pref.scheduled else None,
                "status": pref.status,
                "alerts_enabled": data["preferred_alerts"],
                "override_today": bool(data["override"]),
                "suggested_departure": pref.suggestion.scheduled.isoformat() if pref.suggestion else None,
                "suggested_leave_by": pref.suggestion.leave_by.isoformat() if pref.suggestion else None,
                "catchable": data["preferred_catchable"],
                "platform": pref.platform,
                "delay_minutes": pref.delay_minutes,
                "exceptions_checked": data["exceptions_checked"],
                "backup": pref.backup.attributes() if pref.backup else None,
                **(pref.train.attributes() if pref.train else {}),
            }
        if self._key == "api_health":
            return {"feeds": data["feed_status"]}
        if self._key == "commute_confidence":
            return {
                **data["travel"],
                "exceptions_checked": data["exceptions_checked"],
                "has_prediction": bool(plan.best and plan.best.has_prediction),
            }
        if self._key in ("smart_commute", "arrive_by"):
            return {
                "status": plan.status,
                "target_status": plan.target_status,
                "arrive_by": plan.target.isoformat() if plan.target else None,
                "margin_minutes": plan.margin,
                "commute_active": data["commute_active"],
                "confidence": data["confidence"],
                **data["travel"],
                "exceptions_checked": data["exceptions_checked"],
                **(plan.best.attributes() if plan.best else {}),
                "next_catchable": plan.first.attributes() if plan.first else None,
                "backup": plan.backup.attributes() if plan.backup else None,
                "minutes_saved": plan.minutes_saved,
            }
        if self._key == "station_arrival_target" and plan.best:
            return {"station": data["from_stop"], **data["travel"], **plan.best.attributes()}
        trip = {
            "next_catchable_train": plan.first,
            "fastest_arrival": plan.fastest,
            "backup_train": plan.backup,
        }.get(self._key, plan.best)
        return trip.attributes() if trip else {}


class GoTransitNextDepartureSensor(CoordinatorEntity[DepartureCoordinator], SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: DepartureCoordinator, entry: ConfigEntry):
        super().__init__(coordinator)
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{entry.entry_id}_{SENSOR_NEXT_DEPARTURE}"
        self._attr_name = "Next Departure"
        self._attr_icon = "mdi:train"
        self._attr_device_info = _device(entry, coordinator.line_name)

    @property
    def native_value(self) -> datetime | None:
        """The next departure as a tz-aware datetime so HA renders it as a
        clock time plus a relative 'in X minutes' countdown."""
        dep = self.coordinator.data.get("next_departure")
        if not dep:
            return None
        # Prefer the full API datetimes ('YYYY-MM-DD HH:MM:SS', naive local).
        raw = dep.get("computed_datetime") or dep.get("scheduled_datetime")
        parsed = dt_util.parse_datetime(raw) if raw else None
        if parsed is None:
            # Fall back to a bare 'HH:MM', anchored to today's local date.
            hhmm = dep.get("computed_time") or dep.get("scheduled_time")
            if not hhmm:
                return None
            try:
                t = datetime.strptime(hhmm, "%H:%M").time()
            except ValueError:
                return None
            parsed = dt_util.now().replace(
                hour=t.hour, minute=t.minute, second=0, microsecond=0, tzinfo=None
            )
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)
        return parsed

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        dep = self.coordinator.data.get("next_departure") or {}
        return {
            "trip_number": dep.get("trip_number"),
            "destination": dep.get("destination"),
            "line": dep.get("line_name"),
            "service_type": dep.get("service_type"),
            "direction": dep.get("direction_code"),
            "scheduled_time": dep.get("scheduled_time"),
            "computed_time": dep.get("computed_time"),
            "departure_status": dep.get("departure_status"),
            "scheduled_platform": dep.get("scheduled_platform"),
            "actual_platform": dep.get("actual_platform"),
            "status": dep.get("status"),
            "delay_minutes": dep.get("delay_minutes"),
            "is_cancelled": dep.get("is_cancelled", False),
            "stop_is_cancelled": dep.get("stop_is_cancelled", False),
            "stop_is_stopping": dep.get("stop_is_stopping", True),
            "latitude": dep.get("latitude"),
            "longitude": dep.get("longitude"),
            "update_time": dep.get("update_time"),
            "updated_at": self.coordinator.data.get("updated_at"),
        }


class GoTransitPlatformSensor(CoordinatorEntity[DepartureCoordinator], SensorEntity):
    """Boarding platform for the next departure.

    Reports the actual platform once GO posts it, falling back to the
    scheduled platform. `track_confirmed` is True when the actual platform
    is known — useful for a 'platform now posted' automation."""

    def __init__(self, coordinator: DepartureCoordinator, entry: ConfigEntry):
        super().__init__(coordinator)
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{entry.entry_id}_{SENSOR_PLATFORM}"
        self._attr_name = "Platform"
        self._attr_icon = "mdi:bus-stop"
        self._attr_device_info = _device(entry, coordinator.line_name)

    @property
    def native_value(self) -> str | None:
        dep = self.coordinator.data.get("next_departure") or {}
        return dep.get("actual_platform") or dep.get("scheduled_platform")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        dep = self.coordinator.data.get("next_departure") or {}
        return {
            "scheduled_platform": dep.get("scheduled_platform"),
            "actual_platform": dep.get("actual_platform"),
            "track_confirmed": bool(dep.get("actual_platform")),
            "trip_number": dep.get("trip_number"),
            "updated_at": self.coordinator.data.get("updated_at"),
        }


class GoTransitStatusSensor(CoordinatorEntity[DepartureCoordinator], SensorEntity):
    """Human-readable status of the next departure.

    Derived from cancellation + delay rather than the API's cryptic status
    codes, which are kept as attributes."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options: ClassVar[list[str]] = ["Cancelled", "Delayed", "On time", "Unknown"]

    def __init__(self, coordinator: DepartureCoordinator, entry: ConfigEntry):
        super().__init__(coordinator)
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{entry.entry_id}_{SENSOR_STATUS}"
        self._attr_name = "Status"
        self._attr_icon = "mdi:information-outline"
        self._attr_device_info = _device(entry, coordinator.line_name)

    @property
    def native_value(self) -> str:
        dep = self.coordinator.data.get("next_departure")
        if not dep:
            return "Unknown"
        if dep.get("is_cancelled") or dep.get("stop_is_cancelled"):
            return "Cancelled"
        delay = dep.get("delay_minutes") or 0
        if delay > 0:
            return "Delayed"
        return "On time"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        dep = self.coordinator.data.get("next_departure") or {}
        return {
            "delay_minutes": dep.get("delay_minutes"),
            "departure_status": dep.get("departure_status"),
            "raw_status": dep.get("status"),
            "is_cancelled": dep.get("is_cancelled", False),
            "stop_is_cancelled": dep.get("stop_is_cancelled", False),
            "trip_number": dep.get("trip_number"),
            "updated_at": self.coordinator.data.get("updated_at"),
        }


class GoTransitDelaySensor(CoordinatorEntity[DepartureCoordinator], SensorEntity):
    def __init__(self, coordinator: DepartureCoordinator, entry: ConfigEntry):
        super().__init__(coordinator)
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{entry.entry_id}_{SENSOR_DELAY}"
        self._attr_name = "Delay"
        self._attr_icon = "mdi:clock-alert-outline"
        self._attr_native_unit_of_measurement = "min"
        self._attr_device_info = _device(entry, coordinator.line_name)

    @property
    def native_value(self) -> int:
        dep = self.coordinator.data.get("next_departure")
        if not dep:
            return 0
        return dep.get("delay_minutes") or 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        dep = self.coordinator.data.get("next_departure") or {}
        return {
            "trip_number": dep.get("trip_number"),
            "departure_status": dep.get("departure_status"),
            "status": dep.get("status"),
            "is_cancelled": dep.get("is_cancelled", False),
        }


class GoTransitDeparturesSensor(CoordinatorEntity[DepartureCoordinator], SensorEntity):
    def __init__(self, coordinator: DepartureCoordinator, entry: ConfigEntry):
        super().__init__(coordinator)
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{entry.entry_id}_{SENSOR_DEPARTURES}"
        self._attr_name = "Upcoming Departures"
        self._attr_icon = "mdi:train-variant"
        self._attr_device_info = _device(entry, coordinator.line_name)

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data.get("departures", []))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "departures": self.coordinator.data.get("departures", []),
            "from": self.coordinator.data.get("from_stop"),
            "to": self.coordinator.data.get("to_stop"),
            "updated_at": self.coordinator.data.get("updated_at"),
        }


class GoTransitVehiclePositionSensor(CoordinatorEntity[VehicleCoordinator], SensorEntity):
    def __init__(self, coordinator: VehicleCoordinator, entry: ConfigEntry):
        super().__init__(coordinator)
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{entry.entry_id}_{SENSOR_VEHICLE_POSITION}"
        self._attr_name = "Active Trains"
        self._attr_icon = "mdi:train-car"
        self._attr_device_info = _device(entry, coordinator.line_name)

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data.get("vehicle_positions", []))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "trains": self.coordinator.data.get("vehicle_positions", []),
            "in_commute_window": self.coordinator.data.get("in_commute_window"),
            "poll_interval_seconds": int(self.coordinator.update_interval.total_seconds()),
            "updated_at": self.coordinator.data.get("updated_at"),
        }


class GoTransitAlertsSensor(CoordinatorEntity[AlertCoordinator], SensorEntity):
    def __init__(self, coordinator: AlertCoordinator, entry: ConfigEntry):
        super().__init__(coordinator)
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{entry.entry_id}_{SENSOR_ALERTS}"
        self._attr_name = "Service Alerts"
        self._attr_icon = "mdi:alert-circle-outline"
        self._attr_device_info = _device(entry, coordinator.line_name)

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data.get("alerts", []))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "alerts": self.coordinator.data.get("alerts", []),
            "updated_at": self.coordinator.data.get("updated_at"),
        }


class GoTransitConsistSensor(CoordinatorEntity[ConsistCoordinator], SensorEntity):
    """Number of cars on the next train.

    Primary source is the car count (`cars`) reported for the matching trip
    in the live vehicle feed, which every API key can read. The detailed car
    lineup from Fleet/Consist/All is layered on top *when available* — that
    endpoint is restricted (403 for most keys), so it's treated as a bonus,
    not a requirement."""

    def __init__(
        self,
        coordinator: ConsistCoordinator,
        vehicle_coordinator: VehicleCoordinator,
        entry: ConfigEntry,
    ):
        super().__init__(coordinator)
        self._veh = vehicle_coordinator
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{entry.entry_id}_{SENSOR_CONSIST}"
        self._attr_name = "Cars"
        self._attr_icon = "mdi:train-car-passenger"
        self._attr_native_unit_of_measurement = "cars"
        self._attr_device_info = _device(entry, coordinator.line_name)

    def _vehicle_cars(self) -> int | None:
        """Car count for the next-departure trip from the live vehicle feed."""
        trip_number = (self.coordinator.data or {}).get("trip_number")
        if not trip_number:
            return None
        for train in (self._veh.data or {}).get("vehicle_positions", []):
            if str(train.get("trip_number", "")).strip() == str(trip_number).strip():
                try:
                    return int(train.get("cars"))
                except (ValueError, TypeError):
                    return None
        return None

    @property
    def native_value(self) -> int | None:
        # Fleet consist count if the endpoint is accessible, else the live
        # vehicle feed's car count.
        return self.coordinator.data.get("coach_count") or self._vehicle_cars()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        return {
            "trip_number": data.get("trip_number"),
            "consist_number": data.get("consist_number"),
            "engine_number": data.get("engine_number"),
            "lineup": data.get("lineup", []),
            "cars_source": "fleet" if data.get("coach_count") else "vehicle_feed",
            "updated_at": data.get("updated_at"),
        }

    async def async_added_to_hass(self) -> None:
        """Also refresh when the vehicle coordinator updates."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._veh.async_add_listener(self.async_write_ha_state)
        )


class GoTransitGuaranteeSensor(CoordinatorEntity[GuaranteeCoordinator], SensorEntity):
    """Whether GO's service guarantee applies to the next departure."""

    def __init__(self, coordinator: GuaranteeCoordinator, entry: ConfigEntry):
        super().__init__(coordinator)
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{entry.entry_id}_{SENSOR_GUARANTEE}"
        self._attr_name = "Service Guarantee"
        self._attr_icon = "mdi:shield-check-outline"
        self._attr_device_info = _device(entry, coordinator.line_name)

    @property
    def native_value(self) -> str:
        """'Active' or 'Not active' — readable state for the UI."""
        return "Active" if self.coordinator.data.get("guarantee_active") else "Not active"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        return {
            "trip_number": data.get("trip_number"),
            "reason": data.get("reason"),
            "affected_stops": data.get("affected_stops", []),
            "updated_at": data.get("updated_at"),
        }
