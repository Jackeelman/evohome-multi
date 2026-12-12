"""Binary sensors: the battery and the connection of every zone.

Honeywell does not report battery levels, only faults: a low battery and a
lost connection, of the zone's actuators (radiator valves) and of its sensor.
"""

from __future__ import annotations

import evohomeasync2 as evo
from evohomeasync2.const import SZ_FAULT_TYPE, FaultType

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import EvoConfigEntry
from .climate import (
    as_camel_case,
    controller_device,
    is_supported_zone,
    zone_device,
    zone_unique_id,
)
from .coordinator import EvoCoordinator

PARALLEL_UPDATES = 0

LOW_BATTERY_FAULTS = frozenset({FaultType.ZON_A_LB, FaultType.ZON_S_LB})
CONNECTION_FAULTS = frozenset({FaultType.ZON_A_CL, FaultType.ZON_S_CL})


def _fault_key(fault_type: object) -> str:
    """Return a fault type in one spelling (the library keeps unknown ones as sent)."""
    return str(fault_type).replace("_", "").lower()


LOW_BATTERY_KEYS = frozenset(_fault_key(f) for f in LOW_BATTERY_FAULTS)
CONNECTION_KEYS = frozenset(_fault_key(f) for f in CONNECTION_FAULTS)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EvoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the battery and connection sensors of every zone."""
    coordinator = entry.runtime_data
    devices = dr.async_get(hass)
    entities: list[EvoZoneFaultSensor] = []
    for tcs in coordinator.systems:
        # The zone devices are parts of the controller's device, which must
        # exist first (whichever platform is set up first creates it).
        parent = devices.async_get_or_create(
            config_entry_id=entry.entry_id, **controller_device(coordinator, tcs)
        )
        for zone in tcs.zones:
            if is_supported_zone(zone):
                entities.append(EvoZoneBattery(coordinator, zone, parent.id))
                entities.append(EvoZoneConnectivity(coordinator, zone, parent.id))
    async_add_entities(entities)


class EvoZoneFaultSensor(CoordinatorEntity[EvoCoordinator], BinarySensorEntity):
    """A binary sensor of a zone, worked out from its active faults."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _suffix: str
    _fault_keys: frozenset[str]

    def __init__(
        self, coordinator: EvoCoordinator, zone: evo.Zone, parent_device_id: str
    ) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator)
        self._zone = zone
        self._attr_unique_id = f"{zone_unique_id(zone)}_{self._suffix}"
        self._attr_device_info = zone_device(zone, parent_device_id)

    def _faults(self) -> list[str]:
        """Return the active faults of the zone this sensor reports on."""
        return [
            str(fault[SZ_FAULT_TYPE])
            for fault in self._zone.active_faults
            if _fault_key(fault[SZ_FAULT_TYPE]) in self._fault_keys
        ]

    @property
    def extra_state_attributes(self) -> dict[str, list[str]]:
        """Return the faults behind the state, as Honeywell spells them."""
        return {
            "faults": [
                as_camel_case(fault) if "_" in fault else fault
                for fault in self._faults()
            ]
        }


class EvoZoneBattery(EvoZoneFaultSensor):
    """On when a radiator valve or the sensor of the zone has a low battery."""

    _attr_device_class = BinarySensorDeviceClass.BATTERY
    _suffix = "battery"
    _fault_keys = LOW_BATTERY_KEYS

    @property
    def is_on(self) -> bool:
        """Return True if a battery is low."""
        return bool(self._faults())


class EvoZoneConnectivity(EvoZoneFaultSensor):
    """On while the radiator valves and the sensor of the zone are reachable."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _suffix = "connectivity"
    _fault_keys = CONNECTION_KEYS

    @property
    def is_on(self) -> bool:
        """Return True if the controller can reach the zone's devices."""
        return not self._faults()
