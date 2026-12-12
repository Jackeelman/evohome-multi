"""Climate entities: the controller (system mode) and its heating zones.

The behaviour follows Home Assistant's own evohome integration, so existing
automations keep working after the switch.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import StrEnum
import logging
import re
from typing import Any

import evohomeasync2 as evo
from evohomeasync2.const import (
    SZ_SINCE,
    SZ_SYSTEM_MODE,
    SZ_TIME_UNTIL,
    SZ_UNTIL,
    SystemMode as EvoSystemMode,
    ZoneMode as EvoZoneMode,
    ZoneModelType as EvoZoneModelType,
    ZoneType as EvoZoneType,
)

from homeassistant.components.climate import (
    PRESET_AWAY,
    PRESET_ECO,
    PRESET_HOME,
    PRESET_NONE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, PRECISION_TENTHS, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import EvoConfigEntry
from .const import DOMAIN
from .coordinator import EvoCoordinator

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1

PRESET_CUSTOM = "Custom"

TCS_PRESET_TO_HA = {
    EvoSystemMode.AWAY: PRESET_AWAY,
    EvoSystemMode.CUSTOM: PRESET_CUSTOM,
    EvoSystemMode.AUTO_WITH_ECO: PRESET_ECO,
    EvoSystemMode.DAY_OFF: PRESET_HOME,
}
HA_PRESET_TO_TCS = {v: k for k, v in TCS_PRESET_TO_HA.items()}

EVO_PRESET_TO_HA = {
    EvoZoneMode.FOLLOW_SCHEDULE: PRESET_NONE,
    EvoZoneMode.TEMPORARY_OVERRIDE: "temporary",
    EvoZoneMode.PERMANENT_OVERRIDE: "permanent",
}
HA_PRESET_TO_EVO = {v: k for k, v in EVO_PRESET_TO_HA.items()}


def as_snake_case(mode: str) -> str:
    """Return a CamelCase mode (as used by the actions) as the library spells it."""
    return re.sub(r"(?<!^)(?=[A-Z])", "_", mode).lower()


def as_camel_case(mode: str) -> str:
    """Return a snake_case mode of the library as the vendor (and HA) spells it."""
    return "".join(word.capitalize() for word in mode.split("_"))


def _revert(val: Any, key: str | None = None) -> Any:
    """Return a status as the vendor sends it: CamelCase modes, ISO date/times."""
    if isinstance(val, dict):
        return {k: _revert(v, k) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_revert(v) for v in val]
    if isinstance(val, datetime) and key in (SZ_SINCE, SZ_TIME_UNTIL, SZ_UNTIL):
        return val.isoformat()
    if isinstance(val, StrEnum):
        return as_camel_case(val.value)
    return val


def zone_unique_id(zone: evo.Zone) -> str:
    """Return the unique id of a zone, as the evohome integration does."""
    # Some systems have no distinct id for their only zone.
    return f"{zone.id}z" if zone.id == zone.tcs.id else zone.id


def controller_device(
    coordinator: EvoCoordinator, tcs: evo.ControlSystem
) -> dict[str, Any]:
    """Return the device of a controller, as keyword arguments."""
    location = coordinator.location
    name = location.name
    if len(coordinator.systems) > 1:
        name = f"{location.name} {tcs.id}"
    return {
        "identifiers": {(DOMAIN, tcs.id)},
        "name": name,
        "manufacturer": "Honeywell (Resideo)",
        "model": str(tcs.model),
        "serial_number": tcs.id,
    }


def zone_device(zone: evo.Zone, parent_device_id: str) -> DeviceInfo:
    """Return the device of a zone: a part (child device) of its controller's.

    Every zone is its own device, so it can have its own area.
    """
    return dr.ChildDeviceInfo(
        identifiers={(DOMAIN, zone_unique_id(zone))},
        name=zone.name,
        parent_device_id=parent_device_id,
    )


def is_supported_zone(zone: evo.Zone) -> bool:
    """Return True for heating zones and thermostats."""
    return (
        zone.model == EvoZoneModelType.HEATING_ZONE
        or zone.type == EvoZoneType.THERMOSTAT
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EvoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the controller(s) and zones of a location."""
    coordinator = entry.runtime_data
    devices = dr.async_get(hass)
    entities: list[EvoController | EvoZone] = []
    for tcs in coordinator.systems:
        controller = EvoController(coordinator, tcs)
        entities.append(controller)
        # The zones are parts (child devices) of the controller's device, which
        # must therefore exist first.
        parent = devices.async_get_or_create(
            config_entry_id=entry.entry_id, **controller.controller_device
        )
        for zone in tcs.zones:
            if is_supported_zone(zone):
                entities.append(EvoZone(coordinator, zone, parent.id))
            else:
                _LOGGER.warning(
                    "Zone %s (%s, %s) overgeslagen: onbekend zonetype",
                    zone.name,
                    zone.type,
                    zone.model,
                )
    async_add_entities(entities)


class EvoClimateEntity(CoordinatorEntity[EvoCoordinator], ClimateEntity):
    """Base for the controller and the zones."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator: EvoCoordinator, unique_id: str) -> None:
        """Initialise the entity."""
        super().__init__(coordinator)
        self._attr_unique_id = unique_id

    # Entity services: they target climate entities of this integration, so
    # both kinds get every handler and refuse the ones that are not theirs.

    async def async_refresh_system(self) -> None:
        """Fetch the latest state (and schedules) now."""
        for tcs in self.coordinator.systems:
            for zone in tcs.zones:
                await self.coordinator.async_fetch_schedule(zone)
        await self.coordinator.async_refresh()

    async def async_set_system_mode(self, **kwargs: Any) -> None:
        """Set the system mode (controllers only)."""
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_a_controller"
        )

    async def async_reset_system(self) -> None:
        """Reset the system (controllers only)."""
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_a_controller"
        )

    async def async_set_zone_override(self, **kwargs: Any) -> None:
        """Override the setpoint (zones only)."""
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_a_zone"
        )

    async def async_clear_zone_override(self) -> None:
        """Return to the schedule (zones only)."""
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_a_zone"
        )


class EvoController(EvoClimateEntity):
    """The controller (temperature control system) of a location.

    It has no setpoint of its own: it shows and sets the system mode.
    """

    _attr_icon = "mdi:thermostat"
    _attr_precision = PRECISION_TENTHS

    def __init__(self, coordinator: EvoCoordinator, tcs: evo.ControlSystem) -> None:
        """Initialise the controller."""
        super().__init__(coordinator, tcs.id)
        self._tcs = tcs
        self.controller_device = controller_device(coordinator, tcs)
        self._attr_device_info = DeviceInfo(**self.controller_device)
        self._modes = [m[SZ_SYSTEM_MODE] for m in tcs.allowed_system_modes]
        self._attr_preset_modes = [
            TCS_PRESET_TO_HA[m] for m in self._modes if m in TCS_PRESET_TO_HA
        ]
        self._attr_supported_features = (
            ClimateEntityFeature.TURN_OFF | ClimateEntityFeature.TURN_ON
        )
        if self._attr_preset_modes:
            self._attr_supported_features |= ClimateEntityFeature.PRESET_MODE

    @property
    def hvac_mode(self) -> HVACMode:
        """Return off when the heating is switched off for the whole system."""
        if self._tcs.mode in (EvoSystemMode.HEATING_OFF, EvoSystemMode.OFF):
            return HVACMode.OFF
        return HVACMode.HEAT

    @property
    def preset_mode(self) -> str | None:
        """Return the system mode as a preset (none for Auto)."""
        return TCS_PRESET_TO_HA.get(self._tcs.mode)

    @property
    def native_current_temperature(self) -> float | None:
        """Return the average temperature of the zones."""
        temps = [z.temperature for z in self._tcs.zones if z.temperature is not None]
        return round(sum(temps) / len(temps), 1) if temps else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the same status attribute as the evohome integration."""
        return {
            "status": _revert(
                {
                    "activeSystemFaults": list(self._tcs.active_faults)
                    + list(self._tcs.gateway.active_faults),
                    "system_id": self._tcs.id,
                    "system_mode_status": self._tcs.system_mode_status,
                }
            ),
            "location": self.coordinator.location.name,
        }

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Switch the whole system to Auto (heat) or off."""
        # the client falls back to Heat/Off where Auto/HeatingOff aren't allowed
        if hvac_mode == HVACMode.OFF:
            await self.coordinator.async_call(self._tcs.set_heatingoff())
        else:
            await self.coordinator.async_call(self._tcs.set_auto())

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set a system mode; any unknown preset means Auto."""
        mode = HA_PRESET_TO_TCS.get(preset_mode, EvoSystemMode.AUTO)
        await self.coordinator.async_call(self._tcs.set_mode(mode))

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Refuse: a controller has no setpoint of its own."""
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="controller_no_setpoint"
        )

    async def async_set_system_mode(self, **kwargs: Any) -> None:
        """Set a system mode, permanently or for a duration/period."""
        mode: str = kwargs["mode"]
        allowed = [
            m for m in self._modes if m != EvoSystemMode.AUTO_WITH_RESET
        ]
        if as_snake_case(mode) not in allowed:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="mode_not_supported",
                translation_placeholders={
                    "mode": mode,
                    "modes": ", ".join(as_camel_case(m) for m in allowed),
                },
            )
        # the client checks the duration/period, and works out when it ends
        duration: timedelta | None = kwargs.get("duration")
        period: timedelta | None = kwargs.get("period")
        if period is not None:
            request = self._tcs.set_mode(as_snake_case(mode), period=period)
        else:
            request = self._tcs.set_mode(as_snake_case(mode), duration=duration)
        await self.coordinator.async_call(request)

    async def async_reset_system(self) -> None:
        """Set Auto and put every zone back on its schedule."""
        # emulated by the client if the system has no AutoWithReset
        await self.coordinator.async_call(self._tcs.reset())


class EvoZone(EvoClimateEntity):
    """A heating zone."""

    _attr_icon = "mdi:radiator"
    _attr_preset_modes = list(HA_PRESET_TO_EVO)
    _attr_supported_features = (
        ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.TURN_ON
    )

    def __init__(
        self, coordinator: EvoCoordinator, zone: evo.Zone, parent_device_id: str
    ) -> None:
        """Initialise the zone."""
        super().__init__(coordinator, zone_unique_id(zone))
        self._zone = zone
        self._tcs = zone.tcs
        self._attr_device_info = zone_device(zone, parent_device_id)
        if coordinator.high_precision:
            self._attr_precision = PRECISION_TENTHS
        else:
            self._attr_precision = zone.setpoint_capabilities["value_resolution"]

    @property
    def native_current_temperature(self) -> float | None:
        """Return the temperature, in tenths when available."""
        if (temp := self.coordinator.temps.get(self._zone.id)) is not None:
            return temp
        return self._zone.temperature

    @property
    def native_target_temperature(self) -> float | None:
        """Return the current setpoint."""
        return self._zone.target_heat_temperature

    @property
    def min_temp(self) -> float:
        """Return the lowest setpoint (5 by default)."""
        return self._zone.min_heat_setpoint

    @property
    def max_temp(self) -> float:
        """Return the highest setpoint (35 by default)."""
        return self._zone.max_heat_setpoint

    @property
    def hvac_mode(self) -> HVACMode | None:
        """Return off when the setpoint is at its minimum."""
        if self._tcs.mode in (EvoSystemMode.AWAY, EvoSystemMode.HEATING_OFF):
            return HVACMode.AUTO
        if self.native_target_temperature is None:
            return None
        if self.native_target_temperature <= self.min_temp:
            return HVACMode.OFF
        return HVACMode.HEAT

    @property
    def preset_mode(self) -> str | None:
        """Return the zone mode (or the system mode when that rules)."""
        if self._tcs.mode in (EvoSystemMode.AWAY, EvoSystemMode.HEATING_OFF):
            return TCS_PRESET_TO_HA.get(self._tcs.mode)
        return EVO_PRESET_TO_HA.get(self._zone.mode)

    def _switchpoints(self) -> dict[str, Any]:
        try:
            this_sp = self._zone.this_switchpoint
            next_sp = self._zone.next_switchpoint
        except (evo.NotFetchedError, evo.InvalidGetScheduleError):
            return {}  # the schedule has yet to be fetched (or is invalid)
        if this_sp is None or next_sp is None:  # the zone has no schedule
            return {}
        this_from, this_temp = this_sp
        next_from, next_temp = next_sp
        return {
            "this_sp_from": this_from,
            "this_sp_temp": this_temp,
            "next_sp_from": next_from,
            "next_sp_temp": next_temp,
        }

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the same status attribute as the evohome integration."""
        return {
            "status": _revert(
                {
                    "activeFaults": list(self._zone.active_faults),
                    "setpoints": self._switchpoints(),
                    "zone_id": self._zone.id,
                    "setpoint_status": self._zone.setpoint_status,
                    "temperature_status": self._zone.temperature_status,
                }
            ),
            "location": self.coordinator.location.name,
        }

    async def _async_next_switchpoint(self) -> datetime | None:
        if not self._switchpoints():
            await self.coordinator.async_fetch_schedule(self._zone)
        return self._switchpoints().get("next_sp_from")

    async def _async_set(self, temperature: float, until: datetime | None) -> None:
        until = dt_util.as_utc(until) if until else None
        await self.coordinator.async_call(
            self._zone.set_temperature(temperature, until=until)
        )

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set a setpoint until the next switchpoint (or keep a permanent one)."""
        temperature = kwargs[ATTR_TEMPERATURE]
        until: datetime | None = None
        if self._zone.mode == EvoZoneMode.TEMPORARY_OVERRIDE:
            until = self._zone.until
        elif self._zone.mode == EvoZoneMode.FOLLOW_SCHEDULE:
            until = await self._async_next_switchpoint()
        await self._async_set(temperature, until)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Off: minimum setpoint permanently. Heat: back to the schedule."""
        if hvac_mode == HVACMode.OFF:
            await self._async_set(self.min_temp, None)
        else:
            await self.coordinator.async_call(self._zone.reset())

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """none: schedule. temporary: until next switchpoint. permanent."""
        evo_mode = HA_PRESET_TO_EVO.get(preset_mode, EvoZoneMode.FOLLOW_SCHEDULE)
        if evo_mode == EvoZoneMode.FOLLOW_SCHEDULE:
            await self.coordinator.async_call(self._zone.reset())
            return
        until = None
        if evo_mode == EvoZoneMode.TEMPORARY_OVERRIDE:
            until = await self._async_next_switchpoint()
        await self._async_set(self._zone.target_heat_temperature, until)

    async def async_set_zone_override(self, **kwargs: Any) -> None:
        """Set a setpoint permanently, for a duration or until the next switchpoint."""
        temperature = max(min(kwargs["setpoint"], self.max_temp), self.min_temp)
        until: datetime | None = None
        if (duration := kwargs.get("duration")) is not None:
            if duration.total_seconds() == 0:
                until = await self._async_next_switchpoint()
            else:
                until = dt_util.now() + duration
        await self._async_set(temperature, until)

    async def async_clear_zone_override(self) -> None:
        """Return to the schedule."""
        await self.coordinator.async_call(self._zone.reset())


# Home Assistant before 2026.12 has no native_* temperatures on climate entities.
if not hasattr(ClimateEntity, "native_current_temperature"):  # pragma: no cover
    EvoClimateEntity._attr_temperature_unit = UnitOfTemperature.CELSIUS  # noqa: SLF001
    for _cls in (EvoController, EvoZone):
        _cls.current_temperature = _cls.native_current_temperature  # type: ignore[method-assign]
    EvoZone.target_temperature = EvoZone.native_target_temperature  # type: ignore[method-assign]
