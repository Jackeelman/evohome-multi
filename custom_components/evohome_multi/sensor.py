"""Sensors: the outdoor temperature Honeywell shows for a location.

It comes from the old API, and only for locations that have it: Honeywell
looks up the weather for the location's address.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import EvoConfigEntry
from .climate import controller_device
from .coordinator import EvoCoordinator

PARALLEL_UPDATES = 0

# The weather keys of the old API (a location's "weather" object).
WEATHER_TEMPERATURE = "temperature"
WEATHER_UNITS = "units"
WEATHER_HUMIDITY = "humidity"
WEATHER_CONDITION = "condition"
WEATHER_PHRASE = "phrase"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EvoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the outdoor temperature sensor, if Honeywell has the weather."""
    coordinator = entry.runtime_data
    if not coordinator.weather_supported:
        return
    tcs = coordinator.systems[0]
    async_add_entities(
        [EvoOutdoorTemperature(coordinator, DeviceInfo(**controller_device(coordinator, tcs)))]
    )


class EvoOutdoorTemperature(CoordinatorEntity[EvoCoordinator], SensorEntity):
    """The outdoor temperature at the location, as Honeywell reports it."""

    _attr_has_entity_name = True
    _attr_translation_key = "outdoor_temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: EvoCoordinator, device_info: DeviceInfo) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.location_id}_outdoor_temperature"
        self._attr_device_info = device_info

    @property
    def _weather(self) -> dict[str, Any] | None:
        return self.coordinator.weather

    @property
    def available(self) -> bool:
        """Return True while Honeywell reports the weather."""
        return (
            super().available
            and self._weather is not None
            and self._weather.get(WEATHER_TEMPERATURE) is not None
        )

    @property
    def native_value(self) -> float | None:
        """Return the outdoor temperature."""
        if self._weather is None:
            return None
        return self._weather.get(WEATHER_TEMPERATURE)

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the unit Honeywell reports in."""
        if self._weather and self._weather.get(WEATHER_UNITS) == "Fahrenheit":
            return UnitOfTemperature.FAHRENHEIT
        return UnitOfTemperature.CELSIUS

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the rest of the weather: humidity and condition."""
        if self._weather is None:
            return {}
        return {
            WEATHER_HUMIDITY: self._weather.get(WEATHER_HUMIDITY),
            WEATHER_CONDITION: self._weather.get(WEATHER_CONDITION),
            WEATHER_PHRASE: self._weather.get(WEATHER_PHRASE),
        }
