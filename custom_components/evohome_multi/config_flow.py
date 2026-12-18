"""Config flow: log in, then pick a location. One entry per location."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import aiohttp
import evohomeasync2 as ec2
import probatio as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_PASSWORD, CONF_SCAN_INTERVAL, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er, selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .account import TokenManager, account_key
from .const import (
    CONF_HIGH_PRECISION,
    CONF_LOCATION_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
)
from .legacy import (
    active_legacy_entities,
    async_adopt_legacy_entities,
    legacy_entities,
)

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): selector.TextSelector(
            selector.TextSelectorConfig(
                type=selector.TextSelectorType.EMAIL, autocomplete="username"
            )
        ),
        vol.Required(CONF_PASSWORD): selector.TextSelector(
            selector.TextSelectorConfig(
                type=selector.TextSelectorType.PASSWORD,
                autocomplete="current-password",
            )
        ),
    }
)


class EvohomeMultiConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add an evohome location."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise the flow."""
        self._username = ""
        self._password = ""
        self._locations: dict[str, str] = {}  # id -> name

    async def _async_login(self, username: str, password: str) -> str | None:
        """Log in and read the locations. Return an error key, or None."""
        token_manager = TokenManager(
            self.hass, username, password, async_get_clientsession(self.hass)
        )
        client = ec2.EvohomeClient(token_manager)
        try:
            await client.setup()
        except ec2.BadUserCredentialsError:
            return "invalid_auth"
        except ec2.ApiRateLimitExceededError:
            return "rate_limit"
        except ec2.AuthenticationFailedError:
            return "cannot_connect"
        except (ec2.EvohomeError, aiohttp.ClientError, TimeoutError):
            return "cannot_connect"
        except Exception:
            _LOGGER.exception("Onverwachte fout bij het inloggen")
            return "unknown"
        self._locations = {loc.id: loc.name for loc in client.locations}
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the account."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._username = user_input[CONF_USERNAME].strip()
            self._password = user_input[CONF_PASSWORD]
            if (error := await self._async_login(self._username, self._password)) is None:
                return await self.async_step_location()
            errors["base"] = error
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_location(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick one of the locations not added yet."""
        configured = self._async_current_ids(include_ignore=False)
        available = {i: n for i, n in self._locations.items() if i not in configured}
        if not self._locations:
            return self.async_abort(reason="no_locations")
        if not available:
            return self.async_abort(reason="already_configured")

        if user_input is None and len(available) > 1:
            return self.async_show_form(
                step_id="location",
                data_schema=vol.Schema(
                    {
                        vol.Required(CONF_LOCATION_ID): selector.SelectSelector(
                            selector.SelectSelectorConfig(
                                options=[
                                    selector.SelectOptionDict(
                                        value=i, label=f"{n} ({i})"
                                    )
                                    for i, n in available.items()
                                ],
                                mode=selector.SelectSelectorMode.LIST,
                            )
                        )
                    }
                ),
                description_placeholders={"username": self._username},
            )

        location_id = (
            user_input[CONF_LOCATION_ID] if user_input else next(iter(available))
        )
        await self.async_set_unique_id(location_id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=available[location_id],
            data={
                CONF_USERNAME: self._username,
                CONF_PASSWORD: self._password,
                CONF_LOCATION_ID: location_id,
            },
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start re-authentication (wrong or changed password)."""
        self._username = entry_data[CONF_USERNAME]
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new password; apply it to every location of the account."""
        errors: dict[str, str] = {}
        if user_input is not None:
            password = user_input[CONF_PASSWORD]
            if (error := await self._async_login(self._username, password)) is None:
                entry = self._get_reauth_entry()
                key = account_key(self._username)
                for other in self.hass.config_entries.async_entries(DOMAIN):
                    if (
                        other.entry_id != entry.entry_id
                        and account_key(other.data[CONF_USERNAME]) == key
                    ):
                        self.hass.config_entries.async_update_entry(
                            other, data={**other.data, CONF_PASSWORD: password}
                        )
                        self.hass.config_entries.async_schedule_reload(other.entry_id)
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: password}
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD
                        )
                    )
                }
            ),
            description_placeholders={"username": self._username},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> EvohomeMultiOptionsFlow:
        """Return the options flow."""
        return EvohomeMultiOptionsFlow()


class EvohomeMultiOptionsFlow(OptionsFlowWithReload):
    """Polling interval and temperature precision; taking over evohome entities."""

    def __init__(self) -> None:
        """Initialise the flow."""
        self._legacy: list[er.RegistryEntry] = []

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer the settings, and the takeover when there is something to take over."""
        if self.config_entry.state is ConfigEntryState.LOADED and legacy_entities(
            self.hass, self.config_entry
        ):
            return self.async_show_menu(
                step_id="init", menu_options=["settings", "adopt_legacy"]
            )
        return await self.async_step_settings()

    async def async_step_adopt_legacy(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """List the evohome entities to take over and ask for confirmation."""
        if user_input is None:
            self._legacy = legacy_entities(self.hass, self.config_entry)
            if not self._legacy:
                return self.async_abort(reason="no_legacy")
            if active := active_legacy_entities(self.hass, self._legacy):
                return self.async_abort(
                    reason="legacy_active",
                    description_placeholders={"entities": ", ".join(active)},
                )
            return self.async_show_form(
                step_id="adopt_legacy",
                data_schema=vol.Schema({vol.Required("confirm"): bool}),
                description_placeholders={
                    "entities": "\n".join(f"- {e.entity_id}" for e in self._legacy)
                },
            )

        if not user_input["confirm"]:
            return self.async_abort(reason="adopt_cancelled")
        # Checked again: the evohome integration may have been started meanwhile.
        if active := active_legacy_entities(self.hass, self._legacy):
            return self.async_abort(
                reason="legacy_active",
                description_placeholders={"entities": ", ".join(active)},
            )
        await async_adopt_legacy_entities(self.hass, self.config_entry, self._legacy)
        return self.async_abort(
            reason="adopt_done",
            description_placeholders={"count": str(len(self._legacy))},
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        options = self.config_entry.options
        return self.async_show_form(
            step_id="settings",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                    ): vol.All(
                        selector.NumberSelector(
                            selector.NumberSelectorConfig(
                                min=MIN_SCAN_INTERVAL,
                                max=3600,
                                step=30,
                                unit_of_measurement="s",
                                mode=selector.NumberSelectorMode.BOX,
                            )
                        ),
                        vol.Coerce(int),
                    ),
                    vol.Required(
                        CONF_HIGH_PRECISION,
                        default=options.get(CONF_HIGH_PRECISION, True),
                    ): selector.BooleanSelector(),
                }
            ),
        )
