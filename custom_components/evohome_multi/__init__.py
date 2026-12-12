"""Evohome Multi: several Honeywell evohome systems in Home Assistant.

Every location (house) is its own config entry, so any number of accounts and
locations can be added side by side. Locations of one account share a login.
"""

from __future__ import annotations

from datetime import timedelta
import logging

import probatio as vol

from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_RESTORED,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_USERNAME,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.service import async_register_platform_entity_service
from homeassistant.helpers.typing import ConfigType

from .account import (
    account_key,
    async_get_account,
    async_release_account,
    token_store,
)
from .const import (
    ATTR_DURATION,
    ATTR_PERIOD,
    ATTR_SETPOINT,
    CONF_HIGH_PRECISION,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    LEGACY_DOMAIN,
    MIN_SCAN_INTERVAL,
    SERVICE_CLEAR_ZONE_OVERRIDE,
    SERVICE_REFRESH_SYSTEM,
    SERVICE_RESET_SYSTEM,
    SERVICE_SET_SYSTEM_MODE,
    SERVICE_SET_ZONE_OVERRIDE,
)
from .coordinator import EvoCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.BINARY_SENSOR, Platform.CLIMATE, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type EvoConfigEntry = ConfigEntry[EvoCoordinator]

SET_SYSTEM_MODE_SCHEMA = {
    # the client rejects a mode the system doesn't support (ServiceValidationError)
    vol.Required("mode"): cv.string,
    vol.Exclusive(ATTR_DURATION, "until"): vol.All(
        cv.time_period, vol.Range(min=timedelta(0), max=timedelta(hours=24))
    ),
    vol.Exclusive(ATTR_PERIOD, "until"): vol.All(
        cv.time_period, vol.Range(min=timedelta(days=1), max=timedelta(days=99))
    ),
}
SET_ZONE_OVERRIDE_SCHEMA = {
    vol.Required(ATTR_SETPOINT): vol.All(vol.Coerce(float), vol.Range(min=4, max=35)),
    vol.Optional(ATTR_DURATION): vol.All(
        cv.time_period, vol.Range(min=timedelta(0), max=timedelta(days=1))
    ),
}


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services (they act on the chosen entities)."""
    for service, schema, func in (
        (SERVICE_REFRESH_SYSTEM, None, "async_refresh_system"),
        (SERVICE_SET_SYSTEM_MODE, SET_SYSTEM_MODE_SCHEMA, "async_set_system_mode"),
        (SERVICE_RESET_SYSTEM, None, "async_reset_system"),
        (SERVICE_SET_ZONE_OVERRIDE, SET_ZONE_OVERRIDE_SCHEMA, "async_set_zone_override"),
        (SERVICE_CLEAR_ZONE_OVERRIDE, None, "async_clear_zone_override"),
    ):
        async_register_platform_entity_service(
            hass,
            DOMAIN,
            service,
            entity_domain=CLIMATE_DOMAIN,
            schema=schema,
            func=func,
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: EvoConfigEntry) -> bool:
    """Set up one location."""
    account = async_get_account(
        hass, entry.entry_id, entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD]
    )
    coordinator = EvoCoordinator(
        hass,
        entry,
        account,
        update_interval=timedelta(
            seconds=max(
                entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                MIN_SCAN_INTERVAL,
            )
        ),
        high_precision=entry.options.get(CONF_HIGH_PRECISION, True),
    )
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        async_release_account(hass, entry.entry_id, entry.data[CONF_USERNAME])
        raise

    try:
        _async_adopt_legacy_entities(hass, entry, coordinator)
    except ConfigEntryError:
        async_release_account(hass, entry.entry_id, entry.data[CONF_USERNAME])
        raise

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EvoConfigEntry) -> bool:
    """Unload a location."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        async_release_account(hass, entry.entry_id, entry.data[CONF_USERNAME])
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: EvoConfigEntry) -> None:
    """Remove the token cache once no location of the account is left."""
    key = account_key(entry.data[CONF_USERNAME])
    if not any(
        account_key(e.data[CONF_USERNAME]) == key
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.entry_id != entry.entry_id
    ):
        await token_store(hass, entry.data[CONF_USERNAME]).async_remove()


@callback
def _async_adopt_legacy_entities(
    hass: HomeAssistant, entry: EvoConfigEntry, coordinator: EvoCoordinator
) -> None:
    """Take over the entities of the evohome integration this one replaces.

    Same unique id means the same system or zone, so the entity keeps its
    entity id, name, area, aliases and history. This works only when the old
    integration is no longer loaded (removed from configuration.yaml).
    """
    from .climate import is_supported_zone, zone_unique_id  # noqa: PLC0415

    unique_ids = set()
    for tcs in coordinator.systems:
        unique_ids.add(tcs.id)
        unique_ids.update(zone_unique_id(z) for z in tcs.zones if is_supported_zone(z))

    registry = er.async_get(hass)
    legacy = [
        e
        for e in registry.entities.values()
        if e.platform == LEGACY_DOMAIN
        and e.domain == CLIMATE_DOMAIN
        and e.unique_id in unique_ids
        and registry.async_get_entity_id(CLIMATE_DOMAIN, DOMAIN, e.unique_id) is None
    ]

    active = [
        e.entity_id
        for e in legacy
        if (state := hass.states.get(e.entity_id)) is not None
        and state.state != STATE_UNKNOWN
        and not state.attributes.get(ATTR_RESTORED)
    ]
    if active:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="legacy_active",
            translation_placeholders={"entities": ", ".join(sorted(active))},
        )

    for entity in legacy:
        if hass.states.get(entity.entity_id) is not None:
            # The "unavailable" placeholder of the unloaded old integration.
            hass.states.async_remove(entity.entity_id)
        registry.async_update_entity_platform(
            entity.entity_id, DOMAIN, new_config_entry_id=entry.entry_id
        )
        _LOGGER.info("%s overgenomen van de evohome-integratie", entity.entity_id)
