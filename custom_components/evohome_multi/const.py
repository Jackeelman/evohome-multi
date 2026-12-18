"""Constants for Evohome Multi."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "evohome_multi"

# The platform name of Home Assistant's own (YAML) evohome integration. Its
# entities can be taken over (an admin step in the options), so entity ids,
# names and areas stay the same.
LEGACY_DOMAIN: Final = "evohome"

CONF_LOCATION_ID: Final = "location_id"
CONF_HIGH_PRECISION: Final = "high_precision"

DEFAULT_SCAN_INTERVAL: Final = 300  # seconds
MIN_SCAN_INTERVAL: Final = 60  # seconds

# Schedules rarely change: fetch them again only after this long (the current
# and next switchpoint are worked out from the cached schedule).
SCHEDULE_MAX_AGE: Final = timedelta(hours=6)

# High-precision temperatures (old API) are fetched once for the whole account
# and shared by its locations within this window.
V1_TEMPS_MAX_AGE: Final = timedelta(seconds=30)

# The weather at a location (old API) changes slowly: with high-precision
# temperatures off it is fetched only this often.
WEATHER_MAX_AGE: Final = timedelta(minutes=30)

STORAGE_VERSION: Final = 1

ATTR_SETPOINT: Final = "setpoint"
ATTR_DURATION: Final = "duration"
ATTR_PERIOD: Final = "period"

SERVICE_REFRESH_SYSTEM: Final = "refresh_system"
SERVICE_SET_SYSTEM_MODE: Final = "set_system_mode"
SERVICE_RESET_SYSTEM: Final = "reset_system"
SERVICE_SET_ZONE_OVERRIDE: Final = "set_zone_override"
SERVICE_CLEAR_ZONE_OVERRIDE: Final = "clear_zone_override"
