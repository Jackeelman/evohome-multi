# Evohome Multi

🇬🇧 [English version](README.md)

Met Evohome Multi bedien en bewaak je **Honeywell evohome-verwarming** in Home Assistant. Dat kan één huis zijn, maar ook meerdere: een tweede woning, een vakantiehuis, een appartement dat je verhuurt, of het systeem van familie met een eigen account. Elk systeem verschijnt als een eigen apparaat met daaronder elke zone, zodat je ze in de juiste ruimtes kunt zetten, op dashboards kunt tonen en in automatiseringen kunt gebruiken.

> Dit is een onofficiële integratie. Honeywell en Resideo zijn niet betrokken bij dit project.

## Wat heb je nodig

- Een **evohome-systeem** dat je in de app *Total Connect Comfort* (de internationale/Europese versie) kunt bedienen.
- Het **e-mailadres en wachtwoord** van dat account. Je vult ze in Home Assistant in; ze worden alleen naar Honeywell gestuurd.
- **Home Assistant 2026.12** of nieuwer.

## Wat kan het wel en niet

| Wel | Niet |
| --- | --- |
| Meerdere accounts naast elkaar, elk met één of meer locaties | **Warm water / boiler (DHW, water heater)**: wordt niet ondersteund en verschijnt niet in Home Assistant |
| Systeemmodus per locatie: Auto, Eco, Afwezig, Vrije dag, Aangepast, Uit | Schema's aanpassen (ze worden wel gelezen en getoond) |
| Per zone: actuele temperatuur, setpoint, tijdelijk of permanent aanpassen, terug naar schema | Systemen uit de Amerikaanse Total Connect Comfort-omgeving |
| Huidig en volgend schakelpunt per zone | Lokale bediening zonder internet (alles gaat via de Honeywell-cloud) |
| Per zone: lege batterij en verbroken verbinding van radiatorknoppen en sensor | Batterijpercentages, signaalsterkte en klepstanden (Honeywell geeft die niet door) |
| Per locatie: ketelstoringen, verbinding van de gateway en de buitentemperatuur | |

## Installeren

**Via de Marketplace (HACS):** zoek *Evohome Multi* en installeer hem. Staat hij er (nog) niet tussen, voeg deze repository dan toe als *Custom repository* (type Integratie). Herstart daarna Home Assistant.

**Handmatig:** kopieer `custom_components/evohome_multi` naar `/config/custom_components/evohome_multi` en herstart Home Assistant.

## Instellen

1. Ga naar **Instellingen → Apparaten en diensten → Integratie toevoegen** en kies **Evohome Multi**.
2. Log in met je Total Connect Comfort-account.
3. Heeft het account meerdere locaties, kies er dan één. Elke locatie wordt een eigen item.
4. Voor een volgende locatie of een ander account voeg je de integratie gewoon nog een keer toe.

Locaties van hetzelfde account delen één aanmelding, zodat Honeywell niet extra vaak een login ziet. Verander je het wachtwoord, dan vraagt Home Assistant één keer om het nieuwe; dat geldt dan voor alle locaties van dat account.

## Wat je krijgt

Per locatie één **controller-apparaat** met daaronder per zone een eigen **zone-apparaat**. Zet elk zone-apparaat in de ruimte waar die zone hoort.

- **Controller** (`climate.<locatie>`): de systeemmodus voor het hele huis. *Verwarmen* is Auto, *Uit* zet de verwarming uit. Presets: `eco`, `away`, `home` (vrije dag) en `Custom`, voor zover jouw systeem ze kent.
- **Zones** (`climate.<locatie>_<zone>`): actuele temperatuur en setpoint. Presets: `none` (volgt het schema), `temporary` (tot het volgende schakelpunt) en `permanent`.
- **Batterij** (`binary_sensor.<locatie>_<zone>_battery`, per zone): *Laag* als een radiatorknop of de sensor van de zone een bijna lege batterij meldt.
- **Verbinding** (`binary_sensor.<locatie>_<zone>_connectivity`, per zone): *Verbroken* als de controller een radiatorknop of de sensor van de zone niet meer bereikt.
- **Ketel** (per controller): *Probleem* als de controller de ketel of het ketelrelais kwijt is, of de ketel een storing of onderhoud meldt.
- **Gateway** (per controller): *Verbroken* als Honeywell de internetmodule van het systeem niet meer bereikt. De andere entiteiten tonen dan oude waarden.
- **Buitentemperatuur** (per locatie): het weer dat Honeywell bij het adres van de locatie toont, met `humidity` (luchtvochtigheid) en `condition` als attributen. Alleen voor locaties waarvoor Honeywell het weer heeft; het wordt elke 30 minuten opgehaald (of bij elke poll als temperaturen in tienden aan staan).
- Extra attributen: `status` (setpoints, storingen, modus, schakelpunten) en `location` op de climate-entiteiten; `faults` op de ketel-, gateway-, batterij- en verbindingssensoren.

Honeywell meldt alleen *dat* een batterij bijna leeg is, niet hoe vol hij is. De ketel-, gateway-, batterij- en verbindingssensoren zijn diagnose-entiteiten: ze staan op de apparaatpagina van de zone en zijn te gebruiken in automatiseringen, bijvoorbeeld voor een melding als een batterij bijna leeg is.

De gewone acties `climate.set_temperature`, `climate.set_hvac_mode` en `climate.set_preset_mode` werken, dus ook de standaard thermostaatkaarten op dashboards.

## Acties

Voor wat de standaard climate-acties niet kunnen. Ze werken op de gekozen entiteiten, dus ook op meerdere systemen tegelijk:

| Actie | Op | Wat |
| --- | --- | --- |
| `evohome_multi.set_system_mode` | controller | `mode` (Auto, AutoWithEco, Away, DayOff, Custom, HeatingOff), optioneel `duration` (alleen AutoWithEco, max 24 u) of `period` (Away/DayOff/Custom, 1-99 dagen) |
| `evohome_multi.reset_system` | controller | Auto en alle zones terug op schema |
| `evohome_multi.refresh_system` | controller of zone | direct verversen, schema's inbegrepen |
| `evohome_multi.set_zone_override` | zone | `setpoint`, optioneel `duration` (0 = tot volgend schakelpunt, leeg = permanent) |
| `evohome_multi.clear_zone_override` | zone | terug naar schema |

Voorbeeld: het vakantiehuis een week op afwezig.

```yaml
action: evohome_multi.set_system_mode
target:
  entity_id: climate.vakantiehuis
data:
  mode: Away
  period:
    days: 7
```

## Opties

Per locatie onder **Configureren**:

- **Pollinterval** (standaard 300 s, minimaal 60 s). Honeywell blokkeert te veel verzoeken en telt alle locaties van een account bij elkaar op. Ga met meerdere locaties dus niet te laag.
- **Temperaturen in tienden van een graad**: kost één extra verzoek per account per interval.

Schema's worden hooguit eens per 6 uur opgehaald; het huidige en volgende schakelpunt berekent de integratie zelf. Zo blijft het aantal verzoeken laag, ook met veel zones.

## Overstappen van de ingebouwde evohome-integratie

Gebruik je nu de ingebouwde `evohome`-integratie (via YAML)? Evohome Multi kan de bestaande entiteiten overnemen: dezelfde entity_id, naam, ruimte en geschiedenis, zodat automatiseringen blijven werken. Dat gebeurt alleen als jij erom vraagt en het bevestigt; bij het instellen blijft Evohome Multi van de entiteiten van een andere integratie af.

1. Maak een back-up van Home Assistant.
2. Installeer Evohome Multi (zie boven).
3. Haal het blok `evohome:` uit `configuration.yaml` en herstart Home Assistant. De evohome-entiteiten staan nu op *niet beschikbaar*. **Verwijder ze niet**, anders valt er niets meer over te nemen.
4. Voeg Evohome Multi toe met hetzelfde account en dezelfde locatie. Die begint met eigen entiteiten voor de controller en de zones.
5. Ga naar **Instellingen → Apparaten en diensten → Evohome Multi**, kies de locatie en **Configureren → Evohome-entiteiten overnemen**. Je ziet de lijst met evohome-entiteiten van deze locatie; vink de bevestiging aan en verstuur (daarvoor moet je beheerder zijn).
6. De controller en zones gebruiken nu de oude entiteiten en werken direct weer. De entiteiten die Evohome Multi daarvoor had gemaakt, worden verwijderd.
7. Voeg daarna eventueel andere locaties en accounts toe.

Draait de oude integratie nog, dan neemt Evohome Multi niets over en meldt hij welke entiteiten nog bij `evohome` horen. Zijn er geen evohome-entiteiten om over te nemen, dan gaat **Configureren** direct naar de opties.

Let op:

- Staan de oude entiteiten in een ruimte, dan kan Home Assistant bij het overnemen een nieuwe entity_id voorstellen. Controleer de ids na het overstappen en zet ze zo nodig terug via de entiteit-instellingen.
- De acties heten nu `evohome_multi.*` in plaats van `evohome.*` en kiezen hun doel via `target`. `evohome.refresh_system` wordt `evohome_multi.refresh_system` met de controller als doel.
- Warm water uit de oude integratie komt niet terug.

## Problemen

- **"Te veel verzoeken"**: Honeywell heeft het account tijdelijk afgeremd. De integratie wacht vanzelf; zet het pollinterval hoger als het vaak gebeurt.
- **Inloggen mislukt**: controleer of je met dezelfde gegevens in de Total Connect Comfort-app kunt inloggen.
- **Een zone toont geen temperatuur**: de sensor van die zone geeft niets door (lege batterij of geen verbinding). Kijk naar de batterij- en verbindingssensor van de zone en controleer de zone in de app.
- Meld fouten via [Issues](https://github.com/Jackeelman/evohome-multi/issues) en voeg de diagnostiek toe (**Instellingen → Apparaten en diensten → Evohome Multi → ⋮ → Diagnostiek downloaden**). Wachtwoord, e-mailadres, de accounthouder, het adres en de id's van locatie en gateway (gebruikers-id, locatie-id, gateway-id, MAC-adres) worden daaruit weggelaten.

## Ontwikkelen

```bash
pip install pytest-homeassistant-custom-component "evohome-async>=3.4.0"
pytest
```

De tests draaien in een echte HA-core tegen een nagebootste Honeywell-cloud met twee accounts en drie locaties (`tests/conftest.py`).

Het gedrag van de controller en de zones volgt de evohome-integratie van Home Assistant. Net als Home Assistant valt deze integratie onder de Apache-2.0-licentie (zie `LICENSE`).
