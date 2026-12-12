# Evohome Multi

Home Assistant-integratie voor **meerdere Honeywell evohome-systemen**: meerdere accounts naast elkaar, en per account een of meer locaties (huizen). De integratie vervangt de ingebouwde `evohome`-integratie. Die kan maar één locatie van één account aan en werkt alleen via YAML.

## Wat hij doet

- Instellen via **Instellingen → Apparaten en diensten**, geen YAML. Elke locatie is een eigen item. Voeg een tweede account of locatie toe door de integratie nog een keer toe te voegen.
- Locaties van hetzelfde account delen één login en één tokencache, zodat Honeywell niet extra vaak een aanmelding ziet.
- Per locatie een apparaat (de controller), met per zone een eigen onderdeel-apparaat. Zo kun je elke zone in zijn eigen ruimte zetten:
  - **Controller** (`climate.<locatie>`): de systeemmodus. *Verwarmen* = Auto, *Uit* = HeatingOff, presets `eco`, `away`, `home` (DayOff) en `Custom`, voor zover het systeem ze kent.
  - **Zones** (`climate.<locatie>_<zone>`): temperatuur, setpoint, presets `none` (schema), `temporary` (tot het volgende schakelpunt) en `permanent`.
- Werkt hetzelfde als de ingebouwde integratie, met hetzelfde attribuut `status` (setpoints, faults, modus). Bestaande automatiseringen blijven daardoor werken. Elke entiteit heeft ook het attribuut `location`.
- Temperaturen in tienden van een graad (via de oude API, één verzoek per account). Uit te zetten in de opties.
- Schema's worden hooguit eens per 6 uur opgehaald. Het huidige en volgende schakelpunt berekent hij zelf. Zo blijft het aantal verzoeken laag, ook met veel zones.
- Verandert het wachtwoord, dan vraagt HA één keer om het nieuwe. Dat geldt dan voor alle locaties van het account.
- Geen warmwater (DHW): dat zit niet in deze integratie.

## Acties

Alle acties werken op de gekozen entiteiten, dus ook met meerdere systemen:

| Actie | Op | Wat |
| --- | --- | --- |
| `evohome_multi.set_system_mode` | controller | `mode` (Auto, AutoWithEco, Away, DayOff, Custom, HeatingOff), optioneel `duration` (alleen AutoWithEco, max 24 u) of `period` (Away/DayOff/Custom, 1-99 dagen) |
| `evohome_multi.reset_system` | controller | Auto en alle zones terug op schema |
| `evohome_multi.refresh_system` | controller of zone | direct verversen, schema's inbegrepen |
| `evohome_multi.set_zone_override` | zone | `setpoint`, optioneel `duration` (0 = tot volgend schakelpunt, leeg = permanent) |
| `evohome_multi.clear_zone_override` | zone | terug naar schema |

Voorbeeld:

```yaml
action: evohome_multi.set_system_mode
target:
  entity_id: climate.vakantiehuis
data:
  mode: Away
  period:
    days: 7
```

`climate.set_temperature`, `climate.set_hvac_mode` en `climate.set_preset_mode` werken gewoon.

## Installeren

Vereist Home Assistant 2026.12 of nieuwer (die gebruikt evohome-async 3.4).

**Handmatig:** kopieer `custom_components/evohome_multi` naar `/config/custom_components/evohome_multi` en herstart Home Assistant.

**Via HACS:** voeg deze repository in HACS toe als *Custom repository* (type Integratie) en installeer *Evohome Multi*. HACS kan alleen bij openbare repositories. Staat deze repository op privé, installeer dan handmatig.

## Overstappen van de ingebouwde evohome-integratie

De integratie neemt de bestaande entiteiten over: zelfde systeem- of zone-ID, dus dezelfde entity_id, naam, ruimte, aliassen en geschiedenis. Dat lukt alleen als de oude integratie niet meer draait:

1. Maak een back-up van Home Assistant.
2. Installeer Evohome Multi (zie boven).
3. Haal het blok `evohome:` uit `configuration.yaml` en herstart Home Assistant. De evohome-entiteiten staan nu op *niet beschikbaar*. **Verwijder ze niet**: dan valt er niets meer over te nemen.
4. **Instellingen → Apparaten en diensten → Integratie toevoegen → Evohome Multi**. Log in met hetzelfde account en kies de locatie.
5. De bestaande entiteiten (de controller en de zones, met hun huidige entity_id) worden overgenomen en werken direct weer. Zones of systemen die nieuw zijn, krijgen een nieuwe naam (`climate.<locatie>_<zone>`).
6. Voeg daarna de andere locaties en accounts toe.

Draait de oude integratie nog wel, dan neemt Evohome Multi niets over en meldt hij welke entiteiten nog bij `evohome` horen.

Wat verandert er:

- De acties heten nu `evohome_multi.*` in plaats van `evohome.*` en kiezen hun doel via `target`, niet via `entity_id` in `data`. `evohome.refresh_system` (zonder doel) wordt `evohome_multi.refresh_system` met de controller als doel.
- Er komt per locatie een apparaat bij, met de controller en de zones eronder.

## Opties

Per locatie onder **Configureren**:

- **Pollinterval** (standaard 300 s, minimaal 60 s). Honeywell blokkeert te veel verzoeken en telt alle locaties van een account samen. Ga met meerdere locaties niet te laag.
- **Temperaturen in tienden**: kost één extra verzoek per account per interval.

## Ontwikkelen

```bash
pip install pytest-homeassistant-custom-component "evohome-async>=3.4.0"
pytest
```

De tests draaien in een echte HA-core tegen een nagebootste Honeywell-cloud met twee accounts en drie locaties (`tests/conftest.py`).

Het gedrag van de controller en de zones volgt de evohome-integratie van Home Assistant (Apache-2.0).
