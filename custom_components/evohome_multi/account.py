"""One Honeywell TCC account, shared by every location of that account.

Each location is its own config entry, but locations of the same account share
one login (token cache) and one set of API clients, so adding a second location
does not mean a second login at Honeywell.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import hashlib
import logging
from typing import Any

import aiohttp
import evohomeasync as ec1
from evohomeasync.auth import (
    SZ_SESSION_ID,
    SZ_SESSION_ID_EXPIRES,
    AbstractSessionManager,
)
import evohomeasync2 as ec2
from evohomeasync2.auth import AbstractTokenManager

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN, STORAGE_VERSION, V1_TEMPS_MAX_AGE

_LOGGER = logging.getLogger(__name__)

ACCOUNTS_KEY: HassKey[dict[str, EvoAccount]] = HassKey(f"{DOMAIN}_accounts")


def account_key(username: str) -> str:
    """Return the key of an account: usernames are e-mail addresses."""
    return username.strip().lower()


def token_store(hass: HomeAssistant, username: str) -> Store[dict[str, Any]]:
    """Return the token cache of an account (the file name hides the address)."""
    digest = hashlib.sha256(account_key(username).encode()).hexdigest()[:16]
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{digest}")


class TokenManager(AbstractTokenManager, AbstractSessionManager):
    """Keeps the access token and session id in a store, one file per account."""

    def __init__(
        self,
        hass: HomeAssistant,
        username: str,
        password: str,
        websession: aiohttp.ClientSession,
    ) -> None:
        """Initialise the token manager."""
        super().__init__(username, password, websession)
        self._store = token_store(hass, username)
        self._store_loaded = False

    async def get_access_token(self) -> str:
        """Return a valid access token, from the cache if it is still valid."""
        if not self._store_loaded:
            await self._load_cache()
        return await super().get_access_token()

    async def get_session_id(self) -> str:
        """Return a valid session id, from the cache if it is still valid."""
        if not self._store_loaded:
            await self._load_cache()
        return await super().get_session_id()

    async def _load_cache(self) -> None:
        cache = await self._store.async_load() or {}
        self._store_loaded = True
        if not cache or cache.get("username") != self._client_id:
            return
        try:
            if SZ_SESSION_ID in cache:
                self._session_id = cache[SZ_SESSION_ID]
                expires = cache.get(SZ_SESSION_ID_EXPIRES)
                self._session_id_expires = (
                    datetime.fromisoformat(expires)
                    if expires
                    else datetime.now(tz=UTC) + timedelta(minutes=15)
                )
            self._import_access_token(cache)  # type: ignore[arg-type]
        except (KeyError, TypeError, ValueError):
            _LOGGER.debug("Ignoring an unreadable token cache")
            self.clear_access_token()

    async def save_access_token(self) -> None:
        """Save the access token, its expiry and the refresh token."""
        await self._save_cache()

    async def save_session_id(self) -> None:
        """Save the session id and its expiry."""
        await self._save_cache()

    async def _save_cache(self) -> None:
        cache: dict[str, Any] = {"username": self._client_id}
        if self._access_token:
            cache |= self._export_access_token()
        if self._session_id:
            cache |= self._export_session_id()
        await self._store.async_save(cache)


@dataclass
class EvoAccount:
    """The shared clients of one account."""

    token_manager: TokenManager
    client: ec2.EvohomeClient
    client_v1: ec1.EvohomeClient
    users: set[str] = field(default_factory=set)  # config entry ids
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    v1_enabled: bool = True
    _v1_updated: datetime | None = None

    async def async_load_config(self) -> None:
        """Fetch the user info and the config of all locations (only once)."""
        async with self.lock:
            await self.client.update(dont_update_status=True)

    async def async_v1_temperatures(self, location_id: str) -> dict[str, float | None]:
        """Return the high-precision temperatures of a location.

        One call returns all locations of the account, so it is shared by the
        locations for a short while. Raises ec1.EvohomeError on failure.
        """
        async with self.lock:
            now = datetime.now(tz=UTC)
            if self._v1_updated is None or now - self._v1_updated > V1_TEMPS_MAX_AGE:
                await self.client_v1.update()
                self._v1_updated = now
            location = self.client_v1.location_by_id.get(location_id)
            if location is None:
                return {}
            return await location.get_temperatures(dont_update_status=True)


def async_get_account(
    hass: HomeAssistant, entry_id: str, username: str, password: str
) -> EvoAccount:
    """Return the shared account for a config entry, creating it if needed."""
    accounts = hass.data.setdefault(ACCOUNTS_KEY, {})
    key = account_key(username)
    account = accounts.get(key)
    if account is not None and account.token_manager._secret != password:  # noqa: SLF001
        # The password was changed (re-authentication): start afresh.
        account = None
    if account is None:
        token_manager = TokenManager(
            hass, username, password, async_get_clientsession(hass)
        )
        account = EvoAccount(
            token_manager=token_manager,
            client=ec2.EvohomeClient(token_manager),
            client_v1=ec1.EvohomeClient(token_manager),
            users=accounts[key].users if key in accounts else set(),
        )
        accounts[key] = account
    account.users.add(entry_id)
    return account


def async_release_account(hass: HomeAssistant, entry_id: str, username: str) -> None:
    """Stop using an account; forget it when no location uses it any more."""
    accounts = hass.data.get(ACCOUNTS_KEY, {})
    key = account_key(username)
    if (account := accounts.get(key)) is None:
        return
    account.users.discard(entry_id)
    if not account.users:
        accounts.pop(key, None)
