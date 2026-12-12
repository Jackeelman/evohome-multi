"""Coordinator: polls one Honeywell TCC location."""

from __future__ import annotations

from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
import logging
from typing import Any

import evohomeasync as ec1
import evohomeasync2 as ec2

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryError,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .account import EvoAccount
from .const import CONF_LOCATION_ID, DOMAIN, SCHEDULE_MAX_AGE, WEATHER_MAX_AGE

_LOGGER = logging.getLogger(__name__)


class EvoCoordinator(DataUpdateCoordinator[None]):
    """Fetches the status of every system and zone of one location."""

    config_entry: ConfigEntry
    location: ec2.Location
    systems: list[ec2.ControlSystem]

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        account: EvoAccount,
        *,
        update_interval: timedelta,
        high_precision: bool,
    ) -> None:
        """Initialise the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=update_interval,
        )
        self.account = account
        self.location_id: str = entry.data[CONF_LOCATION_ID]
        self.high_precision = high_precision
        self.temps: dict[str, float | None] = {}
        # The weather at the location (old API); None until known. Locations
        # without it are not asked again (weather_supported False).
        self.weather: dict[str, Any] | None = None
        self.weather_supported: bool | None = None
        self._weather_fetched: datetime | None = None
        self._schedule_fetched: dict[str, datetime] = {}

    async def _async_setup(self) -> None:
        """Fetch the configuration of the location (systems and zones)."""
        try:
            await self.account.async_load_config()
        except ec2.BadUserCredentialsError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ec2.EvohomeError as err:
            raise UpdateFailed(f"Kan de configuratie niet ophalen: {err}") from err

        location = self.account.client.location_by_id.get(self.location_id)
        if location is None:
            raise ConfigEntryError(
                f"Locatie {self.location_id} hoort niet (meer) bij dit account"
            )
        if location.tcs is None:
            raise ConfigEntryError(f"Locatie {self.location_id} heeft geen systeem")
        self.location = location
        self.systems = [location.tcs]

    async def _async_update_data(self) -> None:
        """Fetch the latest modes, temperatures and setpoints."""
        try:
            await self.location.get_status()
        except ec2.BadUserCredentialsError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ec2.ApiRateLimitExceededError as err:
            raise UpdateFailed(
                "Honeywell weigert tijdelijk verzoeken (te veel aanvragen). "
                "Zet het pollinterval hoger als dit vaak gebeurt.",
                retry_after=err.retry_after,
            ) from err
        except ec2.EvohomeError as err:
            raise UpdateFailed(str(err)) from err

        now = datetime.now(tz=UTC)
        weather_due = self.weather_supported is not False and (
            self._weather_fetched is None
            or now - self._weather_fetched > WEATHER_MAX_AGE
        )
        if self.account.v1_enabled and (self.high_precision or weather_due):
            await self._async_update_v1()
        if not self.high_precision or not self.account.v1_enabled:
            self.temps = {}

        await self._async_update_schedules()

    async def _async_update_v1(self) -> None:
        """Get the temperatures in tenths and the weather (old API). Never raises."""
        try:
            status = await self.account.async_v1_status(self.location_id)
        except ec1.BadUserCredentialsError as err:
            _LOGGER.warning(
                "Temperaturen in tienden en het weer niet beschikbaar voor dit account, "
                "uitgezet tot een herstart: %s",
                err,
            )
            self.account.v1_enabled = False
            self.temps = {}
            self.weather = None
            self.weather_supported = False
        except ec1.EvohomeError as err:
            _LOGGER.debug("Temperaturen in tienden en het weer nu niet opgehaald: %s", err)
            self.temps = {}
        else:
            self.temps = status.temperatures
            self.weather = status.weather
            self.weather_supported = status.weather is not None
            self._weather_fetched = datetime.now(tz=UTC)

    async def _async_update_schedules(self) -> None:
        """Fetch a zone schedule when it is missing, old or passed its end."""
        now = datetime.now(tz=UTC)
        for tcs in self.systems:
            for zone in tcs.zones:
                fetched = self._schedule_fetched.get(zone.id)
                if fetched is not None and now - fetched < SCHEDULE_MAX_AGE:
                    continue
                await self.async_fetch_schedule(zone)

    async def async_fetch_schedule(self, zone: ec2.Zone) -> None:
        """Fetch the schedule of one zone. Never raises."""
        try:
            await zone.get_schedule()
        except ec2.InvalidGetScheduleError as err:
            _LOGGER.debug("Zone %s heeft geen (geldig) schema: %s", zone.name, err)
        except ec2.EvohomeError as err:
            _LOGGER.debug("Schema van zone %s niet opgehaald: %s", zone.name, err)
            return
        self._schedule_fetched[zone.id] = datetime.now(tz=UTC)

    async def async_call(self, request: Awaitable[Any]) -> None:
        """Send a command to the system, then refresh the state."""
        try:
            await request
        except ec2.BadApiRequestError as err:  # rejected by the client, not sent
            _LOGGER.debug("Opdracht geweigerd: %s (%s)", err, err.details)
            mode = str(err.details.get("mode") or "")
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="mode_timing",
                translation_placeholders={
                    "mode": "".join(w.capitalize() for w in mode.split("_"))
                },
            ) from err
        except ec2.EvohomeError as err:
            raise HomeAssistantError(f"Evohome weigerde de opdracht: {err}") from err
        await self.async_request_refresh()
