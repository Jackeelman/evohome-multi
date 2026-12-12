"""Fixtures: a fake Honeywell TCC cloud with two accounts and three locations."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from http import HTTPMethod, HTTPStatus
from pathlib import Path
import sys
from typing import Any
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

from evohomeasync2 import exceptions as exc  # noqa: E402

from custom_components.evohome_multi.account import V1Status  # noqa: E402

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

ALLOWED_SYSTEM_MODES = [
    {"systemMode": "HeatingOff", "canBePermanent": True, "canBeTemporary": False},
    {"systemMode": "Auto", "canBePermanent": True, "canBeTemporary": False},
    {"systemMode": "AutoWithReset", "canBePermanent": True, "canBeTemporary": False},
    {
        "systemMode": "AutoWithEco",
        "canBePermanent": True,
        "canBeTemporary": True,
        "maxDuration": "1.00:00:00",
        "timingResolution": "01:00:00",
        "timingMode": "Duration",
    },
    *(
        {
            "systemMode": mode,
            "canBePermanent": True,
            "canBeTemporary": True,
            "maxDuration": "99.00:00:00",
            "timingResolution": "1.00:00:00",
            "timingMode": "Period",
        }
        for mode in ("Away", "DayOff", "Custom")
    ),
]


def _zone_config(zone_id: str, name: str) -> dict[str, Any]:
    return {
        "zoneId": zone_id,
        "modelType": "HeatingZone",
        "setpointCapabilities": {
            "maxHeatSetpoint": 35.0,
            "minHeatSetpoint": 5.0,
            "valueResolution": 0.5,
            "canControlHeat": True,
            "canControlCool": False,
            "allowedSetpointModes": [
                "PermanentOverride",
                "FollowSchedule",
                "TemporaryOverride",
            ],
            "maxDuration": "1.00:00:00",
            "timingResolution": "00:10:00",
        },
        "scheduleCapabilities": {
            "maxSwitchpointsPerDay": 6,
            "minSwitchpointsPerDay": 1,
            "timingResolution": "00:10:00",
            "setpointValueResolution": 0.5,
        },
        "name": name,
        "zoneType": "RadiatorZone",
    }


def _location(
    loc_id: str, name: str, user_id: str, gwy_id: str, tcs_id: str, zones: dict[str, str]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the config and the status of a location."""
    config = {
        "locationInfo": {
            "locationId": loc_id,
            "name": name,
            "streetAddress": "Straat 1",
            "city": "Plaats",
            "country": "Netherlands",
            "postcode": "1234 AB",
            "locationType": "Residential",
            "useDaylightSaveSwitching": True,
            "timeZone": {
                "timeZoneId": "WEuropeStandardTime",
                "displayName": "(UTC+01:00) Amsterdam",
                "offsetMinutes": 60,
                "currentOffsetMinutes": 60,
                "supportsDaylightSaving": True,
            },
            "locationOwner": {
                "userId": user_id,
                "username": "owner@example.com",
                "firstname": "Test",
                "lastname": "Persoon",
            },
        },
        "gateways": [
            {
                "gatewayInfo": {
                    "gatewayId": gwy_id,
                    "mac": "00D02DEE0000",
                    "crc": "1234",
                    "isWiFi": False,
                },
                "temperatureControlSystems": [
                    {
                        "systemId": tcs_id,
                        "modelType": "EvoTouch",
                        "zones": [_zone_config(i, n) for i, n in zones.items()],
                        "allowedSystemModes": copy.deepcopy(ALLOWED_SYSTEM_MODES),
                    }
                ],
            }
        ],
    }
    status = {
        "locationId": loc_id,
        "gateways": [
            {
                "gatewayId": gwy_id,
                "temperatureControlSystems": [
                    {
                        "systemId": tcs_id,
                        "zones": [
                            {
                                "zoneId": i,
                                "name": n,
                                "temperatureStatus": {
                                    "temperature": 20.0,
                                    "isAvailable": True,
                                },
                                "setpointStatus": {
                                    "targetHeatTemperature": 21.0,
                                    "setpointMode": "FollowSchedule",
                                },
                                "activeFaults": [],
                            }
                            for i, n in zones.items()
                        ],
                        "activeFaults": [],
                        "systemModeStatus": {"mode": "Auto", "isPermanent": True},
                    }
                ],
                "activeFaults": [],
            }
        ],
    }
    return config, status


SCHEDULE = {
    "dailySchedules": [
        {
            "dayOfWeek": day,
            "switchpoints": [
                {"heatSetpoint": 21.0, "timeOfDay": "07:00:00"},
                {"heatSetpoint": 16.0, "timeOfDay": "23:00:00"},
            ],
        }
        for day in DAYS
    ]
}


@dataclass
class Account:
    """An account in the fake cloud."""

    password: str
    user_id: str
    locations: list[str]


@dataclass
class FakeCloud:
    """The fake Honeywell TCC cloud."""

    accounts: dict[str, Account] = field(default_factory=dict)
    configs: dict[str, dict[str, Any]] = field(default_factory=dict)
    statuses: dict[str, dict[str, Any]] = field(default_factory=dict)
    puts: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)
    gets: list[str] = field(default_factory=list)
    logins: list[str] = field(default_factory=list)
    rate_limited: bool = False
    # The weather of a location (old API), for locations that have it.
    weather: dict[str, dict[str, Any]] = field(default_factory=dict)
    v1_requests: int = 0

    def add(self, username: str, password: str, user_id: str, *locations) -> None:
        """Add an account with its locations."""
        self.accounts[username] = Account(password, user_id, [])
        for loc in locations:
            config, status = _location(*loc[:2], user_id, *loc[2:])
            self.configs[loc[0]] = config
            self.statuses[loc[0]] = status
            self.accounts[username].locations.append(loc[0])

    def zone_status(self, zone_id: str) -> dict[str, Any]:
        """Return the (mutable) status of a zone."""
        for status in self.statuses.values():
            for gwy in status["gateways"]:
                for tcs in gwy["temperatureControlSystems"]:
                    for zone in tcs["zones"]:
                        if zone["zoneId"] == zone_id:
                            return zone
        raise KeyError(zone_id)

    def tcs_status(self, tcs_id: str) -> dict[str, Any]:
        """Return the (mutable) status of a system."""
        for status in self.statuses.values():
            for gwy in status["gateways"]:
                for tcs in gwy["temperatureControlSystems"]:
                    if tcs["systemId"] == tcs_id:
                        return tcs
        raise KeyError(tcs_id)

    # --- the patched library methods ---

    async def post_token(self, manager: Any, url: str, /, **kwargs: Any) -> dict:
        data = kwargs["data"]
        if "session" in str(url):
            pytest.fail("Unexpected v1 login (the v1 client is patched out)")
        if "Username" in data:
            username = data["Username"]
            self.logins.append(username)
            account = self.accounts.get(username)
            if account is None or account.password != data["Password"]:
                raise exc.BadUserCredentialsError(
                    "invalid_grant", status=HTTPStatus.BAD_REQUEST
                )
        else:
            username = data["refresh_token"].removeprefix("refresh:")
        return {
            "access_token": f"access:{username}",
            "token_type": "bearer",
            "expires_in": 1800,
            "refresh_token": f"refresh:{username}",
            "scope": "EMEA-V1-Basic EMEA-V1-Anonymous",
        }

    async def make_request(
        self, auth: Any, method: HTTPMethod, url: str, /, *, json: Any = None
    ) -> Any:
        headers = await auth._headers({})
        username = headers["Authorization"].split()[1].removeprefix("access:")
        account = self.accounts[username]
        if self.rate_limited:
            raise exc.ApiRateLimitExceededError(
                "429 Too Many Requests", status=HTTPStatus.TOO_MANY_REQUESTS
            )

        if method == HTTPMethod.PUT:
            self.puts.append((username, url, json))
            self._apply_put(url, json)
            return {"id": "1"}

        self.gets.append(url)
        if url == "userAccount":
            return {
                "userId": account.user_id,
                "username": username,
                "firstname": "Test",
                "lastname": "Persoon",
                "streetAddress": "Straat 1",
                "city": "Plaats",
                "postcode": "1234 AB",
                "country": "Netherlands",
                "language": "nlNL",
            }
        if url.startswith("location/installationInfo"):
            return [copy.deepcopy(self.configs[i]) for i in account.locations]
        if url.startswith("location/") and "/status" in url:
            loc_id = url.split("/")[1]
            assert loc_id in account.locations
            return copy.deepcopy(self.statuses[loc_id])
        if url.startswith("temperatureZone/") and url.endswith("/schedule"):
            return copy.deepcopy(SCHEDULE)
        pytest.fail(f"Unexpected request: {method} {url}")

    def _apply_put(self, url: str, body: dict[str, Any]) -> None:
        kind, item_id, what = url.split("/")
        if kind == "temperatureZone" and what == "heatSetpoint":
            zone = self.zone_status(item_id)
            if body["setpointMode"] == "FollowSchedule":
                zone["setpointStatus"] = {
                    "targetHeatTemperature": 21.0,
                    "setpointMode": "FollowSchedule",
                }
            else:
                zone["setpointStatus"] = {
                    "targetHeatTemperature": body["heatSetpointValue"],
                    "setpointMode": body["setpointMode"],
                }
                if body.get("timeUntil"):
                    zone["setpointStatus"]["until"] = body["timeUntil"]
        elif kind == "temperatureControlSystem" and what == "mode":
            tcs = self.tcs_status(item_id)
            mode = body["systemMode"]
            tcs["systemModeStatus"] = {
                "mode": "Auto" if mode == "AutoWithReset" else mode,
                "isPermanent": body.get("permanent", True),
            }
            if body.get("timeUntil"):
                tcs["systemModeStatus"]["timeUntil"] = body["timeUntil"]


ACCOUNT_1 = "eigenaar@example.com"
ACCOUNT_2 = "ouders@example.com"
LOC_HOME = "1000000"
LOC_HOLIDAY = "5000000"
LOC_PARENTS = "6000000"


@pytest.fixture
def cloud() -> FakeCloud:
    """A fake cloud: account 1 has two locations, account 2 has one."""
    fake = FakeCloud()
    fake.add(
        ACCOUNT_1,
        "geheim",
        "100",
        (LOC_HOME, "Huis", "1000009", "1000001", {"1000002": "Woonkamer", "1000003": "Slaapkamer"}),
        (LOC_HOLIDAY, "Vakantiehuis", "5000009", "5000001", {"5000002": "Woonkamer"}),
    )
    fake.add(
        ACCOUNT_2,
        "wachtwoord",
        "200",
        (LOC_PARENTS, "Ouders", "6000009", "6000001", {"6000002": "Kamer"}),
    )
    # Only the home has the weather.
    fake.weather[LOC_HOME] = {
        "condition": "Cloudy",
        "temperature": 4.5,
        "units": "Celsius",
        "humidity": 87,
        "phrase": "Bewolkt",
    }

    async def make_request(auth, method, url, /, *, json=None):
        return await fake.make_request(auth, method, url, json=json)

    async def post_token(manager, url, /, **kwargs):
        return await fake.post_token(manager, url, **kwargs)

    async def v1_status(account, location_id):
        fake.v1_requests += 1
        if location_id not in fake.statuses:
            return V1Status({}, None)
        temps = {}
        for gwy in fake.statuses[location_id]["gateways"]:
            for tcs in gwy["temperatureControlSystems"]:
                for zone in tcs["zones"]:
                    temps[zone["zoneId"]] = zone["temperatureStatus"]["temperature"] + 0.34
        return V1Status(temps, fake.weather.get(location_id))

    with (
        patch("_evohome.auth.AbstractAuth._make_request", make_request),
        patch(
            "evohomeasync2.auth.CredentialsManagerBase._post_request",
            post_token,
        ),
        patch(
            "custom_components.evohome_multi.account.EvoAccount.async_v1_status",
            v1_status,
        ),
    ):
        yield fake


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Allow loading the custom integration."""
    return
