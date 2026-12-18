"""Take over the entities of Home Assistant's own evohome integration.

This never runs by itself: an administrator starts it from the options of a
location (Configure → Take over evohome entities) and confirms it there.
"""

from __future__ import annotations

import logging

from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import ATTR_RESTORED, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, LEGACY_DOMAIN

_LOGGER = logging.getLogger(__name__)


@callback
def legacy_entities(
    hass: HomeAssistant, entry: ConfigEntry
) -> list[er.RegistryEntry]:
    """Return the evohome entities of the systems and zones of this location."""
    from .climate import is_supported_zone, zone_unique_id  # noqa: PLC0415

    coordinator = entry.runtime_data
    unique_ids = set()
    for tcs in coordinator.systems:
        unique_ids.add(tcs.id)
        unique_ids.update(zone_unique_id(z) for z in tcs.zones if is_supported_zone(z))

    registry = er.async_get(hass)
    return sorted(
        (
            e
            for e in registry.entities.values()
            if e.platform == LEGACY_DOMAIN
            and e.domain == CLIMATE_DOMAIN
            and e.unique_id in unique_ids
        ),
        key=lambda e: e.entity_id,
    )


@callback
def active_legacy_entities(
    hass: HomeAssistant, entities: list[er.RegistryEntry]
) -> list[str]:
    """Return the entities the evohome integration still runs."""
    return [
        e.entity_id
        for e in entities
        if (state := hass.states.get(e.entity_id)) is not None
        and state.state != STATE_UNKNOWN
        and not state.attributes.get(ATTR_RESTORED)
    ]


async def async_adopt_legacy_entities(
    hass: HomeAssistant, entry: ConfigEntry, entities: list[er.RegistryEntry]
) -> None:
    """Move the confirmed evohome entities to this location.

    Same unique id means the same system or zone, so the entity keeps its
    entity id, name, area, aliases and history. The entity this integration
    made for it in the meantime is replaced. The location is unloaded while
    the registry changes and set up again afterwards.
    """
    if entry.state is ConfigEntryState.LOADED:
        await hass.config_entries.async_unload(entry.entry_id)

    registry = er.async_get(hass)
    for legacy in entities:
        if own := registry.async_get_entity_id(CLIMATE_DOMAIN, DOMAIN, legacy.unique_id):
            registry.async_remove(own)
        if hass.states.get(legacy.entity_id) is not None:
            # The "unavailable" placeholder of the unloaded evohome integration.
            hass.states.async_remove(legacy.entity_id)
        registry.async_update_entity_platform(
            legacy.entity_id, DOMAIN, new_config_entry_id=entry.entry_id
        )
        _LOGGER.info("%s overgenomen van de evohome-integratie", legacy.entity_id)

    await hass.config_entries.async_setup(entry.entry_id)
