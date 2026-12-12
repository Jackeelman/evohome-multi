"""Diagnostics: the configuration and status of a location, without secrets."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from . import EvoConfigEntry

TO_REDACT = {CONF_PASSWORD, CONF_USERNAME, "postcode", "streetAddress", "city",
             "latitude", "longitude", "name", "username", "firstname", "lastname"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: EvoConfigEntry
) -> dict[str, Any]:
    """Return the diagnostics of one location."""
    coordinator = entry.runtime_data
    location = coordinator.location
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "options": dict(entry.options),
        "location_config": async_redact_data(location.config, TO_REDACT),
        "location_status": location.status,
        "high_precision_temps": coordinator.temps,
        "last_update_success": coordinator.last_update_success,
    }
