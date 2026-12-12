"""Binary sensors worked out from the faults Honeywell reports.

Per zone: the battery and the connection of its radiator valves and sensor.
Per controller: the boiler (and its relays) and the gateway. Honeywell does
not report battery levels or signal strength, only these faults.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import evohomeasync2 as evo
from evohomeasync2.const import SZ_FAULT_TYPE, FaultType

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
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


def _fault_key(fault_type: object) -> str:
    """Return a fault type in one spelling (the library keeps unknown ones as sent)."""
    return str(fault_type).replace("_", "").lower()


def _keys(*faults: FaultType) -> frozenset[str]:
    return frozenset(_fault_key(f) for f in faults)


LOW_BATTERY_KEYS = _keys(FaultType.ZON_A_LB, FaultType.ZON_S_LB)
CONNECTION_KEYS = _keys(FaultType.ZON_A_CL, FaultType.ZON_S_CL)
BOILER_KEYS = _keys(
    FaultType.SYS_B_CL, FaultType.SYS_B_IF, FaultType.SYS_B_SR, FaultType.SYS_C_CL
)
GATEWAY_KEYS = _keys(FaultType.GWY_X_CL)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EvoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the fault sensors of every controller and zone."""
    coordinator = entry.runtime_data
    devices = dr.async_get(hass)
    entities: list[EvoFaultSensor] = []
    for tcs in coordinator.systems:
        device = controller_device(coordinator, tcs)
        entities.append(EvoBoiler(coordinator, tcs, DeviceInfo(**device)))
        entities.append(EvoGateway(coordinator, tcs, DeviceInfo(**device)))
        # The zone devices are parts of the controller's device, which must
        # exist first (whichever platform is set up first creates it).
        parent = devices.async_get_or_create(config_entry_id=entry.entry_id, **device)
        for zone in tcs.zones:
            if is_supported_zone(zone):
                info = zone_device(zone, parent.id)
                entities.append(EvoZoneBattery(coordinator, zone, info))
                entities.append(EvoZoneConnectivity(coordinator, zone, info))
    async_add_entities(entities)


class EvoFaultSensor(CoordinatorEntity[EvoCoordinator], BinarySensorEntity):
    """A binary sensor worked out from active faults."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _suffix: str
    _fault_keys: frozenset[str]
    # True: on while one of the faults is active; False: off while one is.
    _on_when_faulty: bool

    def __init__(
        self, coordinator: EvoCoordinator, item_id: str, device_info: DeviceInfo
    ) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{item_id}_{self._suffix}"
        self._attr_device_info = device_info

    def _all_faults(self) -> Iterable[Any]:
        """Return every active fault of the item the sensor belongs to."""
        raise NotImplementedError

    def _faults(self) -> list[str]:
        """Return the active faults this sensor reports on."""
        return [
            str(fault[SZ_FAULT_TYPE])
            for fault in self._all_faults()
            if _fault_key(fault[SZ_FAULT_TYPE]) in self._fault_keys
        ]

    @property
    def is_on(self) -> bool:
        """Return the state, worked out from the faults."""
        return bool(self._faults()) == self._on_when_faulty

    @property
    def extra_state_attributes(self) -> dict[str, list[str]]:
        """Return the faults behind the state, as Honeywell spells them."""
        return {
            "faults": [
                as_camel_case(fault) if "_" in fault else fault
                for fault in self._faults()
            ]
        }


class EvoZoneFaultSensor(EvoFaultSensor):
    """A fault sensor of a zone."""

    def __init__(
        self, coordinator: EvoCoordinator, zone: evo.Zone, device_info: DeviceInfo
    ) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, zone_unique_id(zone), device_info)
        self._zone = zone

    def _all_faults(self) -> Iterable[Any]:
        return self._zone.active_faults


class EvoZoneBattery(EvoZoneFaultSensor):
    """On when a radiator valve or the sensor of the zone has a low battery."""

    _attr_device_class = BinarySensorDeviceClass.BATTERY
    _suffix = "battery"
    _fault_keys = LOW_BATTERY_KEYS
    _on_when_faulty = True


class EvoZoneConnectivity(EvoZoneFaultSensor):
    """On while the radiator valves and the sensor of the zone are reachable."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _suffix = "connectivity"
    _fault_keys = CONNECTION_KEYS
    _on_when_faulty = False


class EvoSystemFaultSensor(EvoFaultSensor):
    """A fault sensor of a controller (temperature control system)."""

    def __init__(
        self,
        coordinator: EvoCoordinator,
        tcs: evo.ControlSystem,
        device_info: DeviceInfo,
    ) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, tcs.id, device_info)
        self._tcs = tcs

    def _all_faults(self) -> Iterable[Any]:
        return [*self._tcs.active_faults, *self._tcs.gateway.active_faults]


class EvoBoiler(EvoSystemFaultSensor):
    """On when the controller reports a problem with the boiler or its relay."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "boiler"
    _suffix = "boiler"
    _fault_keys = BOILER_KEYS
    _on_when_faulty = True


class EvoGateway(EvoSystemFaultSensor):
    """On while Honeywell can reach the gateway (the system's internet link)."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_translation_key = "gateway"
    _suffix = "gateway"
    _fault_keys = GATEWAY_KEYS
    _on_when_faulty = False
