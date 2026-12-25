# Automationen mit KKT Kolbe

Beispiele für Automationen, Skripte und Dashboards. Die YAML-Beispiele nutzen die aktuelle
Schreibweise (`triggers:`/`actions:`) und lassen sich im Automationseditor über
**⋮ → In YAML bearbeiten** einfügen.

Fertige Vorlagen zum Importieren stehen unter [blueprints/](../blueprints/README.md).

## Entitäts-IDs finden

Home Assistant bildet die IDs aus dem Gerätenamen und dem Entitätsnamen in der Sprache, in der
das Gerät angelegt wurde. Die Beispiele gehen von einer Haube namens **Dunstabzug** und einem
Kochfeld namens **Kochfeld** auf einem deutschen System aus:

| Entität | Beispiel-ID |
|---------|-------------|
| Lüfter der Haube | `fan.dunstabzug` |
| Licht der Haube | `light.dunstabzug_licht` |
| RGB-Licht (HERMES & STYLE, HERMES) | `light.dunstabzug_rgb_licht` |
| Haube an/aus | `switch.dunstabzug_betrieb` |
| Timer endet | `sensor.dunstabzug_timer_endet` |
| Geräte-Ereignisse | `event.dunstabzug_gerate_ereignisse` |
| Kochzone 1 | `number.kochfeld_zone_1_leistungsstufe` (0 bis 25) |
| Aktive Zonen | `sensor.kochfeld_aktive_zonen` |
| Geschätzte Leistung | `sensor.kochfeld_geschatzte_leistung` (W) |
| Kindersicherung | `switch.kochfeld_kindersicherung` |

Die eigenen IDs stehen auf der Geräteseite (**Einstellungen → Geräte & Dienste → KKT Kolbe →
Gerät**) oder unter **Entwicklerwerkzeuge → Zustände**.

> **Nicht verfügbar mitdenken:** Ist ein Gerät nicht erreichbar, sind seine Entitäten
> `unavailable`. Eine Bedingung wie „Licht ist nicht an“ ist dann auch wahr. Wo das stört, auf
> den konkreten Zustand prüfen (`state: "off"` statt `not_state: "on"`).

---

## Haube

### Haube beim Kochen einschalten

Schaltet den Lüfter auf 50 %, sobald eine Kochzone läuft.

```yaml
alias: "Küche: Haube beim Kochen einschalten"
triggers:
  - trigger: numeric_state
    entity_id: sensor.kochfeld_aktive_zonen
    above: 0
actions:
  - action: fan.set_percentage
    target:
      entity_id: fan.dunstabzug
    data:
      percentage: 50
```

Ohne KKT-Kochfeld geht das auch mit einem Leistungsmesser am Herd; dafür gibt es den Blueprint
„Hood with Cooktop“.

### Lüfterstufe nach Zahl der Kochzonen

```yaml
alias: "Küche: Lüfterstufe nach Kochzonen"
triggers:
  - trigger: state
    entity_id: sensor.kochfeld_aktive_zonen
actions:
  - variables:
      zonen: "{{ states('sensor.kochfeld_aktive_zonen') | int(0) }}"
  - choose:
      - conditions: "{{ zonen == 0 }}"
        sequence:
          - delay:
              minutes: 5
          - action: fan.turn_off
            target:
              entity_id: fan.dunstabzug
    default:
      - action: fan.set_percentage
        target:
          entity_id: fan.dunstabzug
        data:
          percentage: "{{ [zonen * 25, 100] | min }}"
mode: restart
```

`mode: restart` bricht die Nachlaufzeit ab, wenn vorher wieder eine Zone angeht.

### Haube nach dem Kochen nachlaufen lassen

```yaml
alias: "Küche: Haube 10 Minuten nach dem Kochen aus"
triggers:
  - trigger: numeric_state
    entity_id: sensor.kochfeld_aktive_zonen
    below: 1
    for:
      minutes: 10
conditions:
  - condition: state
    entity_id: fan.dunstabzug
    state: "on"
actions:
  - action: fan.turn_off
    target:
      entity_id: fan.dunstabzug
```

Für die Haube allein (Lüfter aus nach Zeit, Licht aus nach Zeit) gibt es die Blueprints
„Hood Auto-Off“ und „Hood Light Auto-Off“.

### Benachrichtigung, wenn der Timer abgelaufen ist

Die Entität „Geräte-Ereignisse“ meldet `timer_finished`, wenn der Haubentimer abläuft, und
`timer_cancelled`, wenn er vorher beendet wurde.

```yaml
alias: "Küche: Haubentimer abgelaufen"
triggers:
  - trigger: state
    entity_id: event.dunstabzug_gerate_ereignisse
conditions:
  - condition: template
    value_template: "{{ trigger.to_state.attributes.event_type == 'timer_finished' }}"
actions:
  - action: notify.notify
    data:
      message: "Der Timer der Dunstabzugshaube ist abgelaufen."
```

Weitere Ereignisse: `connection_lost`, `connection_restored`, `connection_mode_changed`,
`filter_cleaning_due` und `zone_error` (Kochfeld). Welche ein Gerät meldet, hängt vom Modell ab.
Der Blueprint „Geräte-Ereignisse melden“ deckt alle ab.

### Abends das RGB-Licht einschalten

```yaml
alias: "Küche: RGB-Licht bei Sonnenuntergang"
triggers:
  - trigger: sun
    event: sunset
actions:
  - action: light.turn_on
    target:
      entity_id: light.dunstabzug_rgb_licht
    data:
      effect: "Blau"
```

Die möglichen Werte für `effect` stehen im Attribut `effect_list` des RGB-Lichts. Alternativ
die mitgelieferten Szenen nutzen, z. B. `scene.dunstabzug_rgb_blau` (siehe
[HOMEKIT.md](HOMEKIT.md)). Das RGB-Licht schaltet das weiße Licht mit ein, weil der Streifen
nur dann reagiert.

---

## Kochfeld

Lies vorher [COOKTOP_SAFETY.md](COOKTOP_SAFETY.md). Automationen, die eine Kochzone
**einschalten**, sind keine gute Idee. Die Beispiele hier überwachen, warnen oder schalten aus.

### Warnung bei langer Kochdauer

```yaml
alias: "Küche: Kochfeld seit 2 Stunden an"
triggers:
  - trigger: numeric_state
    entity_id: sensor.kochfeld_aktive_zonen
    above: 0
    for:
      hours: 2
actions:
  - action: notify.notify
    data:
      title: "Kochfeld"
      message: "Seit 2 Stunden ist mindestens eine Kochzone an."
```

### Kochfeld aus, wenn niemand zu Hause ist

```yaml
alias: "Küche: Kochfeld aus beim Verlassen"
triggers:
  - trigger: numeric_state
    entity_id: zone.home
    below: 1
    for:
      minutes: 5
conditions:
  - condition: numeric_state
    entity_id: sensor.kochfeld_aktive_zonen
    above: 0
actions:
  - action: kkt_kolbe.bulk_power_off
    data:
      device_types:
        - cooktop
      confirm: true
  - action: notify.notify
    data:
      message: "Niemand zu Hause, das Kochfeld wurde ausgeschaltet."
```

`kkt_kolbe.bulk_power_off` schaltet die Geräte über ihren Hauptschalter aus, hier nur die
Kochfelder. `confirm: true` ist Pflicht, ohne passiert nichts. `kkt_kolbe.emergency_stop`
(ebenfalls mit `confirm: true`) schaltet alle KKT-Kolbe-Geräte auf einmal aus.

### Fehler an einer Kochzone melden

```yaml
alias: "Küche: Fehler am Kochfeld"
triggers:
  - trigger: state
    entity_id: event.kochfeld_gerate_ereignisse
conditions:
  - condition: template
    value_template: "{{ trigger.to_state.attributes.event_type == 'zone_error' }}"
actions:
  - action: notify.notify
    data:
      title: "Kochfeld"
      message: "Eine Kochzone meldet einen Fehler."
```

### Kindersicherung nachts einschalten

```yaml
alias: "Küche: Kindersicherung um 22 Uhr"
triggers:
  - trigger: time
    at: "22:00:00"
conditions:
  - condition: state
    entity_id: switch.kochfeld_kindersicherung
    state: "off"
actions:
  - action: switch.turn_on
    target:
      entity_id: switch.kochfeld_kindersicherung
```

### Energie des Kochfelds erfassen

`sensor.kochfeld_geschatzte_leistung` schätzt die Leistung aus den Zonenstufen (100 W pro Stufe,
kein Messwert). Für das Energie-Dashboard daraus einen Energiezähler machen:
**Einstellungen → Geräte & Dienste → Helfer → Helfer erstellen → Integral-Sensor**, Quelle ist
der Leistungssensor, Einheit kWh, Methode „Links“. Für genaue Werte einen echten Zähler am
Kochfeld verwenden.

---

## Actions der Integration

Alle Actions stehen unter **Entwicklerwerkzeuge → Aktionen** mit Beschreibung und Feldern.

| Action | Wofür |
|--------|-------|
| `kkt_kolbe.set_hood_fan_speed` | Lüfterstufe 0 bis 9 setzen (Hauben mit Lüfterstufe als Zahl, z. B. HCM) |
| `kkt_kolbe.set_hood_lighting` | Licht der Haube einschalten (Helligkeit 1 bis 5) oder umschalten |
| `kkt_kolbe.reset_filter_timer` | Filterzähler zurücksetzen (Hauben mit DP „Filter Reset“, `confirm: true`) |
| `kkt_kolbe.set_zone_power` | Leistungsstufe einer Kochzone setzen |
| `kkt_kolbe.set_cooking_timer` | Timer einer Kochzone setzen |
| `kkt_kolbe.bulk_power_off` | Alle Geräte, nur Kochfelder oder nur Hauben ausschalten (`confirm: true`) |
| `kkt_kolbe.emergency_stop` | Notaus für alle Geräte über den Hauptschalter (`confirm: true`) |
| `kkt_kolbe.reconnect_device` | Lokale Verbindung neu aufbauen (oder Button „Neu verbinden“) |
| `kkt_kolbe.sync_all_devices` | Alle Geräte sofort abfragen |
| `kkt_kolbe.rescan_devices` | Netzwerk erneut nach Geräten durchsuchen |
| `kkt_kolbe.get_connection_status` | Verbindungsstatus als Antwort (`response_variable`) |
| `kkt_kolbe.get_firmware_info` | Firmware-Version aus der Cloud als Antwort |
| `kkt_kolbe.update_local_key` | Neuen Local Key eintragen (nur Administratoren) |
| `kkt_kolbe.refresh_smartlife_cache` | SmartLife-Gerätecache neu laden (bei Tuya-Fehler 2008) |
| `kkt_kolbe.download_device_icons` | Gerätebilder aus der Tuya-Cloud nach `/config/www/kkt_kolbe/icons/` laden |

Beispiel mit Antwort:

```yaml
- action: kkt_kolbe.get_connection_status
  response_variable: status
- action: notify.notify
  data:
    message: "{{ status.statuses }}"
```

---

## Dashboard

```yaml
type: vertical-stack
cards:
  - type: tile
    entity: fan.dunstabzug
    features:
      - type: fan-speed
  - type: tile
    entity: light.dunstabzug_licht
  - type: tile
    entity: sensor.dunstabzug_timer_endet
  - type: entities
    title: Kochfeld
    entities:
      - sensor.kochfeld_aktive_zonen
      - sensor.kochfeld_geschatzte_leistung
      - switch.kochfeld_kindersicherung
```

„Timer endet“ ist ein Zeitstempel-Sensor; die Kachel zeigt einen laufenden Countdown.

---

## Wenn eine Automation nicht auslöst

- Unter **Einstellungen → Automationen → Automation → ⋮ → Ablaufverfolgung** sieht man, an
  welcher Stelle sie hängt.
- Stimmt die Entitäts-ID? IDs ändern sich nicht, wenn man das Gerät später umbenennt, außer man
  lässt sie beim Umbenennen mit ändern.
- War das Gerät erreichbar? Siehe [TROUBLESHOOTING.md](../TROUBLESHOOTING.md).
