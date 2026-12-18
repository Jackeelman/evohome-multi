"""Diagnostics: the configuration and status of a location, without secrets."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from . import EvoConfigEntry
from .const import CONF_LOCATION_ID

# evohome-async hands the API data over in snake_case, older versions and the
# raw API use camelCase: both spellings are listed.
TO_REDACT = {
    # login
    CONF_PASSWORD,
    CONF_USERNAME,
    # the account holder (locationInfo.locationOwner)
    "userId",
    "user_id",
    "username",
    "firstname",
    "lastname",
    # the address
    "name",
    "streetAddress",
    "street_address",
    "city",
    "postcode",
    "latitude",
    "longitude",
    # the location and its gateway hardware
    CONF_LOCATION_ID,
    "locationId",
    "gatewayId",
    "gateway_id",
    "mac",
    "crc",
}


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
        "location_status": async_redact_data(location.status, TO_REDACT),
        "high_precision_temps": coordinator.temps,
        "last_update_success": coordinator.last_update_success,
    }
