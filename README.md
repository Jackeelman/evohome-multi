# Evohome Multi

🇳🇱 [Nederlandse versie](README.nl.md)

Evohome Multi lets you control and monitor **Honeywell evohome heating** in Home Assistant. That can be one home, or several: a second home, a holiday home, an apartment you rent out, or a relative's system on its own account. Each system shows up as its own device with every zone beneath it, so you can put zones in the right areas, show them on dashboards and use them in automations.

> This is an unofficial integration. Honeywell and Resideo are not involved in this project.

## What you need

- An **evohome system** you can control in the *Total Connect Comfort* app (the international/European version).
- The **e-mail address and password** of that account. You enter them in Home Assistant; they are only sent to Honeywell.
- **Home Assistant 2026.12** or newer.

## What it can and cannot do

| Supported | Not supported |
| --- | --- |
| Several accounts side by side, each with one or more locations | **Hot water / boiler (DHW, water heater)**: not supported and does not appear in Home Assistant |
| System mode per location: Auto, Eco, Away, Day off, Custom, Off | Editing schedules (they are read and shown) |
| Per zone: current temperature, setpoint, temporary or permanent override, back to schedule | Systems on the US Total Connect Comfort platform |
| Current and next switchpoint per zone | Local control without internet (everything goes through the Honeywell cloud) |
| Per zone: low battery and lost connection of radiator valves and sensor | Battery percentages, signal strength and valve positions (Honeywell does not report them) |
| Per location: boiler faults, gateway connection and the outdoor temperature | |

## Installation

**Via the Marketplace (HACS):** search for *Evohome Multi* and install it. If it is not listed (yet), add this repository as a *Custom repository* (type Integration). Then restart Home Assistant.

**Manually:** copy `custom_components/evohome_multi` to `/config/custom_components/evohome_multi` and restart Home Assistant.

## Setup

1. Go to **Settings → Devices & services → Add integration** and choose **Evohome Multi**.
2. Sign in with your Total Connect Comfort account.
3. If the account has several locations, pick one. Each location becomes its own entry.
4. For another location or another account, simply add the integration again.

Locations of the same account share one sign-in, so Honeywell does not see extra logins. If you change the password, Home Assistant asks for the new one once, and it then applies to every location of that account.

The user interface is available in English and Dutch.

## What you get

Per location one **controller device**, with a separate **zone device** for each zone beneath it. Put each zone device in the area the zone belongs to.

- **Controller** (`climate.<location>`): the system mode for the whole home. *Heat* is Auto, *Off* turns the heating off. Presets: `eco`, `away`, `home` (day off) and `Custom`, as far as your system supports them.
- **Zones** (`climate.<location>_<zone>`): current temperature and setpoint. Presets: `none` (follows the schedule), `temporary` (until the next switchpoint) and `permanent`.
- **Battery** (`binary_sensor.<location>_<zone>_battery`, per zone): *Low* when a radiator valve or the zone's sensor reports a low battery.
- **Connectivity** (`binary_sensor.<location>_<zone>_connectivity`, per zone): *Disconnected* when the controller can no longer reach a radiator valve or the sensor of the zone.
- **Boiler** (per controller): *Problem* when the controller loses the boiler or its relay, or the boiler reports a fault or needs service.
- **Gateway** (per controller): *Disconnected* when Honeywell can no longer reach the system's internet gateway. The other entities then show old values.
- **Outdoor temperature** (per location): the weather Honeywell shows for the location's address, with `humidity` and `condition` as attributes. Only for locations for which Honeywell has the weather; it is fetched every 30 minutes (or with every poll when temperatures in tenths are on).
- Extra attributes: `status` (setpoints, faults, mode, switchpoints) and `location` on the climate entities; `faults` on the boiler, gateway, battery and connectivity sensors.

Honeywell only reports *that* a battery is low, not how full it is. The boiler, gateway, battery and connectivity sensors are diagnostic entities: they appear on the zone's device page and can be used in automations, for example to send a notification when a battery runs low.

The standard actions `climate.set_temperature`, `climate.set_hvac_mode` and `climate.set_preset_mode` work, and so do the standard thermostat cards on dashboards.

## Actions

For what the standard climate actions cannot do. They act on the chosen entities, so also on several systems at once:

| Action | Target | What it does |
| --- | --- | --- |
| `evohome_multi.set_system_mode` | controller | `mode` (Auto, AutoWithEco, Away, DayOff, Custom, HeatingOff), optional `duration` (AutoWithEco only, max 24 h) or `period` (Away/DayOff/Custom, 1-99 days) |
| `evohome_multi.reset_system` | controller | Auto, and every zone back to its schedule |
| `evohome_multi.refresh_system` | controller or zone | refresh now, schedules included |
| `evohome_multi.set_zone_override` | zone | `setpoint`, optional `duration` (0 = until the next switchpoint, empty = permanent) |
| `evohome_multi.clear_zone_override` | zone | back to the schedule |

Example: the holiday home on Away for a week.

```yaml
action: evohome_multi.set_system_mode
target:
  entity_id: climate.holiday_home
data:
  mode: Away
  period:
    days: 7
```

## Options

Per location under **Configure**:

- **Polling interval** (default 300 s, minimum 60 s). Honeywell blocks too many requests and counts all locations of an account together, so do not go too low with several locations.
- **Temperatures in tenths of a degree**: costs one extra request per account per interval.

Schedules are fetched at most once every 6 hours; the integration works out the current and next switchpoint itself. This keeps the number of requests low, even with many zones.

## Switching from the built-in evohome integration

Are you using the built-in `evohome` integration (via YAML)? Evohome Multi can take over the existing entities: the same entity_id, name, area and history, so your automations keep working. It only does so when you ask for it and confirm it; setting up Evohome Multi never touches the entities of another integration.

1. Make a backup of Home Assistant.
2. Install Evohome Multi (see above).
3. Remove the `evohome:` block from `configuration.yaml` and restart Home Assistant. The evohome entities are now *unavailable*. **Do not delete them**, or there is nothing left to take over.
4. Add Evohome Multi with the same account and the same location. It starts with entities of its own for the controller and the zones.
5. Go to **Settings → Devices & services → Evohome Multi**, choose the location and **Configure → Take over evohome entities**. You see the list of evohome entities of this location; tick the confirmation and submit (this needs an administrator).
6. The controller and zones now use the old entities and work again straight away. The entities Evohome Multi had made for them are removed.
7. Then add any other locations and accounts.

If the old integration is still running, Evohome Multi takes nothing over and tells you which entities still belong to `evohome`. Without evohome entities to take over, **Configure** goes straight to the options.

Note:

- If the old entities are assigned to an area, Home Assistant may suggest a new entity_id during the takeover. Check the ids after switching and change them back in the entity settings if needed.
- The actions are now called `evohome_multi.*` instead of `evohome.*` and choose their target with `target`. `evohome.refresh_system` becomes `evohome_multi.refresh_system` with the controller as its target.
- Hot water from the old integration does not come back.

## Troubleshooting

- **"Too many requests"**: Honeywell has temporarily throttled the account. The integration waits by itself; raise the polling interval if it happens often.
- **Sign-in fails**: check that you can sign in to the Total Connect Comfort app with the same details.
- **A zone shows no temperature**: the zone's sensor is not reporting (flat battery or no connection). Check the zone's battery and connectivity sensors, and the zone in the app.
- Report bugs via [Issues](https://github.com/Jackeelman/evohome-multi/issues) and attach the diagnostics (**Settings → Devices & services → Evohome Multi → ⋮ → Download diagnostics**). Password, e-mail address, the account holder, the address and the location and gateway identifiers (user id, location id, gateway id, MAC address) are left out of it.

## Development

```bash
pip install pytest-homeassistant-custom-component "evohome-async>=3.4.0"
pytest
```

The tests run in a real Home Assistant core against a simulated Honeywell cloud with two accounts and three locations (`tests/conftest.py`).

The behaviour of the controller and the zones follows Home Assistant's own evohome integration. Like Home Assistant, this integration is licensed under Apache-2.0 (see `LICENSE`).
