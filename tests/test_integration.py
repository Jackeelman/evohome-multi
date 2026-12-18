"""Tests in a real Home Assistant core against the fake cloud."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from freezegun.api import FrozenDateTimeFactory
import pytest

from homeassistant import config_entries
from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ATTR_PRESET_MODE,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_PRESET_MODE,
    SERVICE_SET_TEMPERATURE,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_RESTORED,
    ATTR_TEMPERATURE,
    CONF_PASSWORD,
    CONF_USERNAME,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.evohome_multi.const import CONF_LOCATION_ID, DOMAIN

from .conftest import (
    ACCOUNT_1,
    ACCOUNT_2,
    LOC_HOLIDAY,
    LOC_HOME,
    LOC_PARENTS,
    FakeCloud,
)

PASSWORDS = {ACCOUNT_1: "geheim", ACCOUNT_2: "wachtwoord"}
TITLES = {LOC_HOME: "Huis", LOC_HOLIDAY: "Vakantiehuis", LOC_PARENTS: "Ouders"}


@pytest.fixture(autouse=True)
def evening(freezer: FrozenDateTimeFactory) -> None:
    """Run at a fixed time: 12 December, 15:00 in Amsterdam."""
    freezer.move_to("2026-12-12T14:00:00+00:00")


def zid(hass: HomeAssistant, unique_id: str) -> str:
    """Return the entity id of a zone (its name comes from its device)."""
    entity_id = er.async_get(hass).async_get_entity_id(CLIMATE_DOMAIN, DOMAIN, unique_id)
    assert entity_id is not None
    return entity_id


async def _add(hass: HomeAssistant, username: str, location_id: str) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLES[location_id],
        unique_id=location_id,
        data={
            CONF_USERNAME: username,
            CONF_PASSWORD: PASSWORDS[username],
            CONF_LOCATION_ID: location_id,
        },
    )
    entry.add_to_hass(hass)
    return entry


async def _setup_all(hass: HomeAssistant) -> list[MockConfigEntry]:
    entries = [
        await _add(hass, ACCOUNT_1, LOC_HOME),
        await _add(hass, ACCOUNT_1, LOC_HOLIDAY),
        await _add(hass, ACCOUNT_2, LOC_PARENTS),
    ]
    # Setting up the first entry sets up the integration with all its entries.
    assert await hass.config_entries.async_setup(entries[0].entry_id)
    await hass.async_block_till_done()
    assert all(e.state is config_entries.ConfigEntryState.LOADED for e in entries)
    return entries


# --- config flow ---


async def test_flow_choose_location(hass: HomeAssistant, cloud: FakeCloud) -> None:
    """An account with two locations asks which one; the second is added directly."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: ACCOUNT_1, CONF_PASSWORD: "geheim"}
    )
    assert result["step_id"] == "location"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_LOCATION_ID: LOC_HOLIDAY}
    )
    assert result["type"] == "create_entry"
    assert result["title"] == "Vakantiehuis"
    assert result["data"][CONF_LOCATION_ID] == LOC_HOLIDAY
    await hass.async_block_till_done()

    # Only one location left: no question.
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: ACCOUNT_1, CONF_PASSWORD: "geheim"}
    )
    assert result["type"] == "create_entry"
    assert result["title"] == "Huis"
    await hass.async_block_till_done()

    # All added.
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: ACCOUNT_1, CONF_PASSWORD: "geheim"}
    )
    assert result["type"] == "abort"
    assert result["reason"] == "already_configured"

    # A second account next to it.
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: ACCOUNT_2, CONF_PASSWORD: "wachtwoord"}
    )
    assert result["type"] == "create_entry"
    assert result["title"] == "Ouders"
    await hass.async_block_till_done()

    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 3
    assert all(e.state is config_entries.ConfigEntryState.LOADED for e in entries)


async def test_flow_wrong_password(hass: HomeAssistant, cloud: FakeCloud) -> None:
    """A wrong password gives an error and lets you try again."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: ACCOUNT_2, CONF_PASSWORD: "fout"}
    )
    assert result["type"] == "form"
    assert result["errors"] == {"base": "invalid_auth"}


async def test_flow_rate_limited(hass: HomeAssistant, cloud: FakeCloud) -> None:
    """A rate limit is reported as such."""
    cloud.rate_limited = True
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: ACCOUNT_2, CONF_PASSWORD: "wachtwoord"}
    )
    assert result["errors"] == {"base": "rate_limit"}


async def test_options(hass: HomeAssistant, cloud: FakeCloud) -> None:
    """The options change the polling interval and precision."""
    entry = await _add(hass, ACCOUNT_2, LOC_PARENTS)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(zid(hass, "6000002")).attributes["current_temperature"] == 20.3

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": 120, "high_precision": False}
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.runtime_data.update_interval == timedelta(seconds=120)
    assert hass.states.get(zid(hass, "6000002")).attributes["current_temperature"] == 20.0


# --- monitoring ---


async def test_three_locations_two_accounts(hass: HomeAssistant, cloud: FakeCloud) -> None:
    """All systems show up; locations of one account share one login."""
    await _setup_all(hass)

    for entity_id in (
        "climate.huis",
        zid(hass, "1000002"),
        zid(hass, "1000003"),
        "climate.vakantiehuis",
        zid(hass, "5000002"),
        "climate.ouders",
        zid(hass, "6000002"),
    ):
        assert hass.states.get(entity_id) is not None, entity_id

    # every zone is its own device, under the controller of its location
    devices, entities = dr.async_get(hass), er.async_get(hass)
    controller = devices.async_get(entities.async_get("climate.huis").device_id)
    zone = devices.async_get(entities.async_get(zid(hass, "1000002")).device_id)
    assert controller.name == "Huis"
    assert zone.name == "Woonkamer"
    assert zone.id != controller.id
    assert zone.parent_device_id == controller.id

    ctl = hass.states.get("climate.huis")
    assert ctl.state == "heat"
    assert ctl.attributes["status"]["system_id"] == "1000001"
    assert ctl.attributes["status"]["system_mode_status"]["mode"] == "Auto"
    assert ctl.attributes["location"] == "Huis"
    assert ctl.attributes["current_temperature"] == 20.0

    zone = hass.states.get(zid(hass, "1000002"))
    assert zone.state == "heat"
    assert zone.attributes[ATTR_TEMPERATURE] == 21.0
    assert zone.attributes["current_temperature"] == 20.3  # high precision
    assert zone.attributes["preset_mode"] == "none"
    status = zone.attributes["status"]
    assert status["zone_id"] == "1000002"
    assert status["setpoints"]["next_sp_temp"] == 16.0
    assert status["setpoint_status"]["setpoint_mode"] == "FollowSchedule"

    assert cloud.logins.count(ACCOUNT_1) == 1
    assert cloud.logins.count(ACCOUNT_2) == 1


async def test_polling_and_schedule_cache(
    hass: HomeAssistant, cloud: FakeCloud, freezer: FrozenDateTimeFactory
) -> None:
    """Status is polled every interval, schedules only every few hours."""
    await _setup_all(hass)
    schedules = sum(1 for u in cloud.gets if u.endswith("/schedule"))
    assert schedules == 4  # one per zone

    cloud.zone_status("1000002")["temperatureStatus"]["temperature"] = 18.5
    freezer.tick(timedelta(minutes=5, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(zid(hass, "1000002")).attributes["current_temperature"] == 18.8
    assert sum(1 for u in cloud.gets if u.endswith("/schedule")) == schedules


async def test_rate_limit_marks_unavailable(
    hass: HomeAssistant, cloud: FakeCloud, freezer: FrozenDateTimeFactory
) -> None:
    """When Honeywell refuses requests, the entities become unavailable."""
    await _setup_all(hass)
    cloud.rate_limited = True
    freezer.tick(timedelta(minutes=5, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(zid(hass, "1000002")).state == STATE_UNAVAILABLE

    cloud.rate_limited = False
    freezer.tick(timedelta(minutes=5, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(zid(hass, "1000002")).state == "heat"


# --- control ---


async def test_zone_set_temperature(hass: HomeAssistant, cloud: FakeCloud) -> None:
    """A new setpoint lasts until the next switchpoint (23:00 local)."""
    await _setup_all(hass)
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {ATTR_ENTITY_ID: zid(hass, "6000002"), ATTR_TEMPERATURE: 19.5},
        blocking=True,
    )
    username, url, body = cloud.puts[-1]
    assert username == ACCOUNT_2
    assert url == "temperatureZone/6000002/heatSetpoint"
    assert body["setpointMode"] == "TemporaryOverride"
    assert body["heatSetpointValue"] == 19.5
    assert body["timeUntil"].startswith("2026-12-12T22:00:00")  # 23:00 in Amsterdam
    await hass.async_block_till_done()
    state = hass.states.get(zid(hass, "6000002"))
    assert state.attributes[ATTR_TEMPERATURE] == 19.5
    assert state.attributes["preset_mode"] == "temporary"


async def test_zone_off_and_back(
    hass: HomeAssistant, cloud: FakeCloud, freezer: FrozenDateTimeFactory
) -> None:
    """Off sets the minimum permanently; heat returns to the schedule."""
    await _setup_all(hass)
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_HVAC_MODE,
        {ATTR_ENTITY_ID: zid(hass, "1000003"), ATTR_HVAC_MODE: "off"},
        blocking=True,
    )
    assert cloud.puts[-1][2] == {
        "setpointMode": "PermanentOverride",
        "heatSetpointValue": 5.0,
    }
    await hass.async_block_till_done()
    assert hass.states.get(zid(hass, "1000003")).state == "off"

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_HVAC_MODE,
        {ATTR_ENTITY_ID: zid(hass, "1000003"), ATTR_HVAC_MODE: "heat"},
        blocking=True,
    )
    assert cloud.puts[-1][2]["setpointMode"] == "FollowSchedule"
    # A second refresh within 10 seconds waits for the debouncer.
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(zid(hass, "1000003")).state == "heat"


async def test_controller_modes(hass: HomeAssistant, cloud: FakeCloud) -> None:
    """The controller switches the whole system; other locations are untouched."""
    await _setup_all(hass)
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_HVAC_MODE,
        {ATTR_ENTITY_ID: "climate.vakantiehuis", ATTR_HVAC_MODE: "off"},
        blocking=True,
    )
    assert cloud.puts[-1][1] == "temperatureControlSystem/5000001/mode"
    assert cloud.puts[-1][2]["systemMode"] == "HeatingOff"
    await hass.async_block_till_done()
    assert hass.states.get("climate.vakantiehuis").state == "off"
    assert hass.states.get("climate.huis").state == "heat"

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_PRESET_MODE,
        {ATTR_ENTITY_ID: "climate.huis", ATTR_PRESET_MODE: "eco"},
        blocking=True,
    )
    assert cloud.puts[-1][2]["systemMode"] == "AutoWithEco"
    await hass.async_block_till_done()
    assert hass.states.get("climate.huis").attributes["preset_mode"] == "eco"

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_TEMPERATURE,
            {ATTR_ENTITY_ID: "climate.huis", ATTR_TEMPERATURE: 20},
            blocking=True,
        )


async def test_services(hass: HomeAssistant, cloud: FakeCloud) -> None:
    """The evohome services, aimed at chosen entities."""
    await _setup_all(hass)

    await hass.services.async_call(
        DOMAIN,
        "set_system_mode",
        {ATTR_ENTITY_ID: "climate.ouders", "mode": "Away", "period": {"days": 3}},
        blocking=True,
    )
    _, url, body = cloud.puts[-1]
    assert url == "temperatureControlSystem/6000001/mode"
    assert body["systemMode"] == "Away"
    assert body["permanent"] is False
    # a period ends at midnight in the location's time zone (UTC+1 in the fake)
    tz = timezone(timedelta(hours=1))
    start = datetime.combine(
        dt_util.utcnow().astimezone(tz).date() + timedelta(days=3), time(), tz
    )
    assert body["timeUntil"].startswith(
        dt_util.as_utc(start).strftime("%Y-%m-%dT%H:%M:%S")
    )

    with pytest.raises(ServiceValidationError):  # a duration is for AutoWithEco
        await hass.services.async_call(
            DOMAIN,
            "set_system_mode",
            {ATTR_ENTITY_ID: "climate.ouders", "mode": "Away", "duration": "02:00:00"},
            blocking=True,
        )
    with pytest.raises(ServiceValidationError):  # not a controller
        await hass.services.async_call(
            DOMAIN,
            "set_system_mode",
            {ATTR_ENTITY_ID: zid(hass, "6000002"), "mode": "Auto"},
            blocking=True,
        )

    await hass.services.async_call(
        DOMAIN, "reset_system", {ATTR_ENTITY_ID: "climate.ouders"}, blocking=True
    )
    assert cloud.puts[-1][2]["systemMode"] == "AutoWithReset"

    await hass.services.async_call(
        DOMAIN,
        "set_zone_override",
        {ATTR_ENTITY_ID: zid(hass, "1000002"), "setpoint": 22, "duration": "01:30:00"},
        blocking=True,
    )
    _, url, body = cloud.puts[-1]
    assert url == "temperatureZone/1000002/heatSetpoint"
    assert body["setpointMode"] == "TemporaryOverride"
    assert body["timeUntil"].startswith("2026-12-12T15:30:00")

    await hass.services.async_call(
        DOMAIN,
        "set_zone_override",
        {ATTR_ENTITY_ID: zid(hass, "1000002"), "setpoint": 18},
        blocking=True,
    )
    assert cloud.puts[-1][2]["setpointMode"] == "PermanentOverride"

    await hass.services.async_call(
        DOMAIN,
        "clear_zone_override",
        {ATTR_ENTITY_ID: zid(hass, "1000002")},
        blocking=True,
    )
    assert cloud.puts[-1][2]["setpointMode"] == "FollowSchedule"

    gets = len(cloud.gets)
    await hass.services.async_call(
        DOMAIN, "refresh_system", {ATTR_ENTITY_ID: "climate.huis"}, blocking=True
    )
    assert len(cloud.gets) > gets


# --- taking over the evohome integration ---


def _legacy_entities(hass: HomeAssistant) -> er.EntityRegistry:
    registry = er.async_get(hass)
    registry.async_get_or_create(
        CLIMATE_DOMAIN, "evohome", "1000001", suggested_object_id="mijn_cv"
    )
    registry.async_get_or_create(
        CLIMATE_DOMAIN, "evohome", "1000002", suggested_object_id="cv_woonkamer"
    )
    registry.async_update_entity("climate.cv_woonkamer", name="CV Woonkamer", area_id="woonkamer")
    return registry


async def _adopt(hass: HomeAssistant, entry: MockConfigEntry, confirm: bool = True):
    """Run the takeover from the options: menu, then the confirmation form."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "menu"
    assert result["menu_options"] == ["settings", "adopt_legacy"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "adopt_legacy"}
    )
    if result["type"] != "form":
        return result
    assert result["step_id"] == "adopt_legacy"
    assert "climate.cv_woonkamer" in result["description_placeholders"]["entities"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"confirm": confirm}
    )
    await hass.async_block_till_done()
    return result


async def test_legacy_untouched_at_setup(hass: HomeAssistant, cloud: FakeCloud) -> None:
    """Setting up never touches the entities of the evohome integration."""
    registry = _legacy_entities(hass)
    hass.states.async_set(
        "climate.cv_woonkamer", STATE_UNAVAILABLE, {ATTR_RESTORED: True}
    )
    await _setup_all(hass)

    assert registry.async_get("climate.cv_woonkamer").platform == "evohome"
    assert registry.async_get("climate.mijn_cv").platform == "evohome"
    assert hass.states.get("climate.cv_woonkamer").state == STATE_UNAVAILABLE
    # Evohome Multi has entities of its own for the same zones.
    assert zid(hass, "1000002") != "climate.cv_woonkamer"


async def test_adopt_legacy_entities(hass: HomeAssistant, cloud: FakeCloud) -> None:
    """Confirmed in the options, the entities keep their id, name and area."""
    registry = _legacy_entities(hass)
    hass.states.async_set(
        "climate.cv_woonkamer", STATE_UNAVAILABLE, {ATTR_RESTORED: True}
    )
    entries = await _setup_all(hass)
    own_zone = zid(hass, "1000002")

    result = await _adopt(hass, entries[0])
    assert result["type"] == "abort"
    assert result["reason"] == "adopt_done"
    assert entries[0].state is config_entries.ConfigEntryState.LOADED

    entry = registry.async_get("climate.cv_woonkamer")
    assert entry.platform == DOMAIN
    assert entry.config_entry_id == entries[0].entry_id
    assert entry.name == "CV Woonkamer"
    assert entry.area_id == "woonkamer"
    assert hass.states.get("climate.cv_woonkamer").attributes[ATTR_TEMPERATURE] == 21.0
    assert hass.states.get("climate.mijn_cv").state == "heat"
    assert zid(hass, "1000002") == "climate.cv_woonkamer"  # no second entity
    assert registry.async_get(own_zone) is None
    # The other zone was not known before: it keeps its own entity.
    assert hass.states.get(zid(hass, "1000003")) is not None

    # Afterwards the options go straight to the settings again.
    result = await hass.config_entries.options.async_init(entries[0].entry_id)
    assert result["type"] == "form"
    assert result["step_id"] == "settings"


async def test_adopt_legacy_cancelled(hass: HomeAssistant, cloud: FakeCloud) -> None:
    """Without the confirmation nothing changes."""
    registry = _legacy_entities(hass)
    entries = await _setup_all(hass)
    result = await _adopt(hass, entries[0], confirm=False)
    assert result["reason"] == "adopt_cancelled"
    assert registry.async_get("climate.cv_woonkamer").platform == "evohome"


async def test_legacy_still_active(hass: HomeAssistant, cloud: FakeCloud) -> None:
    """While the old integration runs, nothing is taken over."""
    registry = _legacy_entities(hass)
    hass.states.async_set("climate.cv_woonkamer", "heat", {})
    entries = await _setup_all(hass)
    result = await _adopt(hass, entries[0])
    assert result["type"] == "abort"
    assert result["reason"] == "legacy_active"
    assert registry.async_get("climate.cv_woonkamer").platform == "evohome"


async def test_diagnostics_redacted(hass: HomeAssistant, cloud: FakeCloud) -> None:
    """Diagnostics carry no account, address or gateway identifiers."""
    from homeassistant.components.diagnostics import (  # noqa: PLC0415
        async_redact_data,
    )

    from custom_components.evohome_multi.diagnostics import (  # noqa: PLC0415
        TO_REDACT,
        async_get_config_entry_diagnostics,
    )

    entries = await _setup_all(hass)
    diag = await async_get_config_entry_diagnostics(hass, entries[0])
    text = repr(diag)
    text += repr(
        async_redact_data(cloud.configs[LOC_HOME], TO_REDACT)  # the raw camelCase
    )
    for secret in (
        PASSWORDS[ACCOUNT_1],
        ACCOUNT_1,
        f"'{cloud.accounts[ACCOUNT_1].user_id}'",  # user id
        f"'{LOC_HOME}'",  # location id
        "'1000009'",  # gateway id
        "owner@example.com",
        "00D02DEE0000",
        "Straat 1",
        "1234 AB",
    ):
        assert secret not in text, secret
    assert diag["location_config"]["location_owner"]["user_id"] == "**REDACTED**"


# --- authentication ---


async def test_reauth_updates_all_locations(
    hass: HomeAssistant, cloud: FakeCloud, freezer: FrozenDateTimeFactory
) -> None:
    """A changed password asks once and is applied to every location of the account."""
    entries = await _setup_all(hass)
    cloud.accounts[ACCOUNT_1].password = "nieuw"
    original_post = cloud.post_token

    async def refuse_refresh(manager, url, /, **kwargs):
        if "Username" not in kwargs["data"]:
            from evohomeasync2 import exceptions as exc  # noqa: PLC0415

            raise exc.AuthenticationFailedError("invalid_grant", status=400)
        return await original_post(manager, url, **kwargs)

    # After a password change Honeywell refuses the stored login as well.
    cloud.post_token = refuse_refresh
    for entry in entries[:2]:
        entry.runtime_data.account.token_manager.clear_access_token()
        entry.runtime_data.account.token_manager._refresh_token = ""  # noqa: SLF001
    freezer.tick(timedelta(minutes=5, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flows
    flow = flows[0]
    assert flow["context"]["source"] == config_entries.SOURCE_REAUTH
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_PASSWORD: "nieuw"}
    )
    assert result["type"] == "abort"
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entries[0].data[CONF_PASSWORD] == "nieuw"
    assert entries[1].data[CONF_PASSWORD] == "nieuw"
    assert entries[2].data[CONF_PASSWORD] == "wachtwoord"
    assert all(e.state is config_entries.ConfigEntryState.LOADED for e in entries)
    # The question for the other location of the account is gone as well.
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_unload_and_remove(hass: HomeAssistant, cloud: FakeCloud) -> None:
    """Removing locations works; the shared login stays while one is left."""
    entries = await _setup_all(hass)
    assert await hass.config_entries.async_remove(entries[1].entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("climate.vakantiehuis") is None
    assert hass.states.get("climate.huis").state == "heat"
    assert entries[0].state is config_entries.ConfigEntryState.LOADED

    assert await hass.config_entries.async_unload(entries[0].entry_id)
    assert await hass.config_entries.async_unload(entries[2].entry_id)


# --- battery and connection sensors ---


def bid(hass: HomeAssistant, unique_id: str) -> str:
    """Return the entity id of a zone's binary sensor."""
    entity_id = er.async_get(hass).async_get_entity_id(
        "binary_sensor", DOMAIN, unique_id
    )
    assert entity_id is not None
    return entity_id


async def test_battery_and_connectivity(
    hass: HomeAssistant, cloud: FakeCloud, freezer: FrozenDateTimeFactory
) -> None:
    """Every zone reports a low battery and a lost connection from its faults."""
    await _setup_all(hass)
    battery = bid(hass, "1000002_battery")
    connectivity = bid(hass, "1000002_connectivity")
    assert hass.states.get(battery).state == "off"
    assert hass.states.get(connectivity).state == "on"
    assert hass.states.get(battery).attributes["device_class"] == "battery"
    assert hass.states.get(connectivity).attributes["device_class"] == "connectivity"

    # Both sensors belong to the zone's own device.
    entities = er.async_get(hass)
    zone_device = entities.async_get(zid(hass, "1000002")).device_id
    assert entities.async_get(battery).device_id == zone_device
    assert entities.async_get(connectivity).device_id == zone_device
    assert entities.async_get(battery).entity_category == er.EntityCategory.DIAGNOSTIC

    cloud.zone_status("1000002")["activeFaults"] = [
        {"faultType": "TempZoneActuatorLowBattery", "since": "2026-12-12T10:24:03"},
        {"faultType": "TempZoneSensorCommunicationLost", "since": "2026-12-12T10:24:03"},
    ]
    freezer.tick(timedelta(minutes=5, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(battery).state == "on"
    assert hass.states.get(battery).attributes["faults"] == ["TempZoneActuatorLowBattery"]
    assert hass.states.get(connectivity).state == "off"
    assert hass.states.get(connectivity).attributes["faults"] == [
        "TempZoneSensorCommunicationLost"
    ]
    # Another zone is not affected.
    assert hass.states.get(bid(hass, "1000003_battery")).state == "off"

    cloud.zone_status("1000002")["activeFaults"] = []
    freezer.tick(timedelta(minutes=5, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(battery).state == "off"
    assert hass.states.get(connectivity).state == "on"


def eid(hass: HomeAssistant, domain: str, unique_id: str) -> str | None:
    """Return the entity id of an entity of this integration, or None."""
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)


async def test_boiler_and_gateway(
    hass: HomeAssistant, cloud: FakeCloud, freezer: FrozenDateTimeFactory
) -> None:
    """The controller reports boiler and gateway faults."""
    await _setup_all(hass)
    boiler = eid(hass, "binary_sensor", "1000001_boiler")
    gateway = eid(hass, "binary_sensor", "1000001_gateway")
    assert boiler and gateway
    assert hass.states.get(boiler).state == "off"
    assert hass.states.get(boiler).attributes["device_class"] == "problem"
    assert hass.states.get(gateway).state == "on"
    assert hass.states.get(gateway).attributes["device_class"] == "connectivity"

    entities = er.async_get(hass)
    controller = entities.async_get(eid(hass, "climate", "1000001")).device_id
    assert entities.async_get(boiler).device_id == controller
    assert entities.async_get(gateway).device_id == controller

    cloud.tcs_status("1000001")["activeFaults"] = [
        {"faultType": "BoilerCommunicationLost", "since": "2026-12-12T10:24:03"}
    ]
    cloud.statuses[LOC_HOME]["gateways"][0]["activeFaults"] = [
        {"faultType": "GatewayCommunicationLost", "since": "2026-12-12T10:24:03"}
    ]
    freezer.tick(timedelta(minutes=5, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(boiler).state == "on"
    assert hass.states.get(boiler).attributes["faults"] == ["BoilerCommunicationLost"]
    assert hass.states.get(gateway).state == "off"
    # The other locations are fine.
    assert hass.states.get(eid(hass, "binary_sensor", "5000001_boiler")).state == "off"


async def test_outdoor_temperature(
    hass: HomeAssistant, cloud: FakeCloud, freezer: FrozenDateTimeFactory
) -> None:
    """Locations with weather get an outdoor temperature sensor, others not."""
    await _setup_all(hass)
    outdoor = eid(hass, "sensor", f"{LOC_HOME}_outdoor_temperature")
    assert outdoor
    state = hass.states.get(outdoor)
    assert float(state.state) == 4.5
    assert state.attributes["unit_of_measurement"] == "°C"
    assert state.attributes["humidity"] == 87
    assert state.attributes["condition"] == "Cloudy"
    assert eid(hass, "sensor", f"{LOC_HOLIDAY}_outdoor_temperature") is None

    cloud.weather[LOC_HOME]["temperature"] = 3.0
    freezer.tick(timedelta(minutes=5, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert float(hass.states.get(outdoor).state) == 3.0


async def test_weather_without_high_precision(
    hass: HomeAssistant, cloud: FakeCloud, freezer: FrozenDateTimeFactory
) -> None:
    """Without tenths the old API is asked only for the weather, not every poll."""
    entry = await _add(hass, ACCOUNT_1, LOC_HOME)
    hass.config_entries.async_update_entry(entry, options={"high_precision": False})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    outdoor = eid(hass, "sensor", f"{LOC_HOME}_outdoor_temperature")
    assert float(hass.states.get(outdoor).state) == 4.5
    requests = cloud.v1_requests

    freezer.tick(timedelta(minutes=5, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert cloud.v1_requests == requests  # the weather is still fresh

    cloud.weather[LOC_HOME]["temperature"] = 2.0
    freezer.tick(timedelta(minutes=30))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert cloud.v1_requests == requests + 1
    assert float(hass.states.get(outdoor).state) == 2.0
    # Zones show whole temperatures, as without the old API.
    assert hass.states.get(zid(hass, "1000002")).attributes["current_temperature"] == 20.0
