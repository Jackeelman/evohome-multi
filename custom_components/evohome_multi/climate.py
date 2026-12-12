"""Climate entities: the controller (system mode) and its heating zones.

The behaviour follows Home Assistant's own evohome integration, so existing
automations keep working after the switch.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any

import evohomeasync2 as evo
from evohomeasync2.const import SZ_CAN_BE_TEMPORARY, SZ_SYSTEM_MODE, SZ_TIMING_MODE
from evohomeasync2.schemas.const import (
    S2_DURATION,
    S2_PERIOD,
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
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import EvoConfigEntry
from .const import DOMAIN
from .coordinator import EvoCoordinator

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1

PRESET_RESET = "Reset"  # all zones back to their schedule
PRESET_CUSTOM = "Custom"

TCS_PRESET_TO_HA = {
    EvoSystemMode.AWAY: PRESET_AWAY,
    EvoSystemMode.CUSTOM: PRESET_CUSTOM,
    EvoSystemMode.AUTO_WITH_ECO: PRESET_ECO,
    EvoSystemMode.DAY_OFF: PRESET_HOME,
    EvoSystemMode.AUTO_WITH_RESET: PRESET_RESET,
}
HA_PRESET_TO_TCS = {v: k for k, v in TCS_PRESET_TO_HA.items()}

EVO_PRESET_TO_HA = {
    EvoZoneMode.FOLLOW_SCHEDULE: PRESET_NONE,
    EvoZoneMode.TEMPORARY_OVERRIDE: "temporary",
    EvoZoneMode.PERMANENT_OVERRIDE: "permanent",
}
HA_PRESET_TO_EVO = {v: k for k, v in EVO_PRESET_TO_HA.items()}


def zone_unique_id(zone: evo.Zone) -> str:
    """Return the unique id of a zone, as the evohome integration does."""
    # Some systems have no distinct id for their only zone.
    return f"{zone.id}z" if zone.id == zone.tcs.id else zone.id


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
    entities: list[EvoController | EvoZone] = []
    for tcs in coordinator.systems:
        entities.append(EvoController(coordinator, tcs))
        for zone in tcs.zones:
            if is_supported_zone(zone):
                entities.append(EvoZone(coordinator, zone))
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
    _attr_temperature_unit = UnitOfTemperature.CELSIUS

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
        location = coordinator.location
        name = location.name
        if len(coordinator.systems) > 1:
            name = f"{location.name} {tcs.id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, tcs.id)},
            name=name,
            manufacturer="Honeywell (Resideo)",
            model=str(tcs.model),
            serial_number=tcs.id,
        )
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
    def current_temperature(self) -> float | None:
        """Return the average temperature of the zones."""
        temps = [z.temperature for z in self._tcs.zones if z.temperature is not None]
        return round(sum(temps) / len(temps), 1) if temps else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the same status attribute as the evohome integration."""
        return {
            "status": {
                "activeSystemFaults": list(self._tcs.active_faults)
                + list(self._tcs.gateway.active_faults),
                "system_id": self._tcs.id,
                "system_mode_status": self._tcs.system_mode_status,
            },
            "location": self.coordinator.location.name,
        }

    async def _async_set_mode(
        self, mode: EvoSystemMode, until: datetime | None = None
    ) -> None:
        until = dt_util.as_utc(until) if until else None
        await self.coordinator.async_call(self._tcs.set_mode(mode, until=until))

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Switch the whole system to Auto (heat) or off."""
        if hvac_mode == HVACMode.HEAT:
            mode = (
                EvoSystemMode.AUTO
                if EvoSystemMode.AUTO in self._modes
                else EvoSystemMode.HEAT
            )
        elif hvac_mode == HVACMode.OFF:
            mode = (
                EvoSystemMode.HEATING_OFF
                if EvoSystemMode.HEATING_OFF in self._modes
                else EvoSystemMode.OFF
            )
        else:
            raise ServiceValidationError(f"Ongeldige hvac_mode: {hvac_mode}")
        await self._async_set_mode(mode)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set a system mode; any unknown preset means Auto."""
        await self._async_set_mode(HA_PRESET_TO_TCS.get(preset_mode, EvoSystemMode.AUTO))

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Refuse: a controller has no setpoint of its own."""
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="controller_no_setpoint"
        )

    async def async_set_system_mode(self, **kwargs: Any) -> None:
        """Set a system mode, permanently or for a duration/period."""
        mode = kwargs["mode"]
        allowed = {m[SZ_SYSTEM_MODE]: m for m in self._tcs.allowed_system_modes}
        if mode not in allowed or mode == EvoSystemMode.AUTO_WITH_RESET:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="mode_not_supported",
                translation_placeholders={
                    "mode": mode,
                    "modes": ", ".join(
                        m for m in allowed if m != EvoSystemMode.AUTO_WITH_RESET
                    ),
                },
            )
        info = allowed[mode]
        duration: timedelta | None = kwargs.get("duration")
        period: timedelta | None = kwargs.get("period")
        timing = info.get(SZ_TIMING_MODE) if info.get(SZ_CAN_BE_TEMPORARY) else None
        if (duration and timing != S2_DURATION) or (period and timing != S2_PERIOD):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="mode_timing",
                translation_placeholders={"mode": mode},
            )
        until: datetime | None = None
        if period:
            until = dt_util.start_of_local_day() + period
        elif duration:
            until = dt_util.now() + duration
        await self._async_set_mode(EvoSystemMode(mode), until)

    async def async_reset_system(self) -> None:
        """Set Auto and put every zone back on its schedule."""
        if EvoSystemMode.AUTO_WITH_RESET not in self._modes:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="mode_not_supported",
                translation_placeholders={
                    "mode": EvoSystemMode.AUTO_WITH_RESET,
                    "modes": ", ".join(self._modes),
                },
            )
        await self._async_set_mode(EvoSystemMode.AUTO_WITH_RESET)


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

    def __init__(self, coordinator: EvoCoordinator, zone: evo.Zone) -> None:
        """Initialise the zone."""
        super().__init__(coordinator, zone_unique_id(zone))
        self._zone = zone
        self._tcs = zone.tcs
        # Zones belong to the device of their location, so their entity ids
        # start with the location: two houses can both have a "Woonkamer".
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, zone.tcs.id)})
        if coordinator.high_precision:
            self._attr_precision = PRECISION_TENTHS
        else:
            self._attr_precision = zone.setpoint_capabilities["value_resolution"]

    @property
    def name(self) -> str:
        """Return the zone name (it can be renamed on the controller)."""
        return self._zone.name

    @property
    def current_temperature(self) -> float | None:
        """Return the temperature, in tenths when available."""
        if (temp := self.coordinator.temps.get(self._zone.id)) is not None:
            return temp
        return self._zone.temperature

    @property
    def target_temperature(self) -> float | None:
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
        if self.target_temperature is None:
            return None
        if self.target_temperature <= self.min_temp:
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
            this_from, this_temp = self._zone.this_switchpoint
            next_from, next_temp = self._zone.next_switchpoint
        except evo.InvalidScheduleError:
            return {}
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
            "status": {
                "activeFaults": list(self._zone.active_faults),
                "setpoints": self._switchpoints(),
                "zone_id": self._zone.id,
                "setpoint_status": self._zone.setpoint_status,
                "temperature_status": self._zone.temperature_status,
            },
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
