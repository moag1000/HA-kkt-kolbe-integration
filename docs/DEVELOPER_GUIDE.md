# Entwickler-Leitfaden

Wie der Code aufgebaut ist und wie ein neues Gerät dazukommt. Setup, Tests und Regeln für PRs
stehen in [CONTRIBUTING.md](../CONTRIBUTING.md); die ausführlichen Architekturregeln in
[CLAUDE.md](../CLAUDE.md).

## Aufbau

```
custom_components/kkt_kolbe/
├── __init__.py            Setup, Migration (Config Entry VERSION 3), Actions registrieren
├── config_flow.py         dünner Einstieg, Logik in flows/
├── flows/                 local, smartlife, iot, manage (Reauth/Reconfigure), options, subentry, common
├── device_types.py        KNOWN_DEVICES: alle Modelle, DPs und Entitäten
├── helpers/
│   ├── device_detection.py  Erkennung über Produkt-ID, Geräte-ID-Muster, Produktname, UDP-Produkt-Key
│   ├── local_key.py         Local Key schreiben (nie loggen)
│   └── validation.py, entries.py, icon_downloader.py
├── device_context.py      DeviceContext: Gerät als eigener Eintrag oder als Subentry eines SmartLife-Kontos
├── coordinator.py         lokaler Coordinator (tinytuya, Push über den offenen Socket)
├── hybrid_coordinator.py  SmartLife, IoT Platform, Hybrid (lokal mit Cloud-Fallback, MQTT-Push)
├── tuya_device.py         lokale Tuya-Verbindung (Protokoll 3.3 bis 3.5)
├── clients/tuya_sharing_client.py   SmartLife (tuya-device-sharing-sdk, QR-Login)
├── api/tuya_cloud_client.py         Tuya IoT Platform
├── pending_writes.py      gemeinsamer Schreib-Overlay pro Gerät und DP (8 s)
├── bitfield_utils.py      Kochfeld-Zonen in einem DP
├── base_entity.py         Basisklasse, entity_unique_id()
├── fan.py, light.py, switch.py, number.py, select.py, sensor.py,
│   binary_sensor.py, button.py, event.py, scene.py     Plattformen
├── services.py, services.yaml   Actions
├── diagnostics.py, repairs.py, discovery.py
└── strings.json, translations/, icons.json, quality_scale.yaml
```

Wichtige Regeln in Kürze:

- **Ein Profil, eine Quelle:** Modelle, DPs und Entitäten stehen nur in `KNOWN_DEVICES`.
  Plattformen erzeugen ihre Entitäten daraus. Erkennung läuft nur über
  `helpers/device_detection.py`, nicht in den Flows.
- **Unique-IDs** kommen aus `entity_unique_id()`:
  `{entry_id}_{platform}_dp{dp}[_zone{n}]_{englischer Profilname}`. Profilnamen deshalb nie
  umbenennen.
- **Schreiben** immer über `pending_writes.async_write_dp()`, keine eigene optimistische Logik
  pro Entität.
- **Laufzeitdaten** in `entry.runtime_data` bzw. `DeviceContext.runtime_data`.
- **Fehlgeschlagene Abrufe** werfen `UpdateFailed`; nie alte Daten als Erfolg zurückgeben.

## Ein neues Gerät hinzufügen

### 1. Daten sammeln

In dieser Reihenfolge:

1. **Diagnose-Download** des Nutzers: Produkt-ID, Kategorie und echte DP-Werte.
2. **Query Things Data Model** aus der Tuya IoT Platform (**Cloud → API Explorer → Device
   Management**): alle DPs mit Typ, Wertebereich und Enum-Werten.
3. Vorhandene Dateien in [`known_configs/`](../known_configs/README.md) und
   [make-all/tuya-local](https://github.com/make-all/tuya-local) (`kktkolbe_*.yaml`).

Festhalten: Produkt-ID, Model-ID, die ersten 18 Zeichen der Geräte-ID, Tuya-Kategorie
(`yyj` Haube, `dcl` Kochfeld, `kfj` hier für den Backofen) und jeden DP.

Oft ist es eine bekannte Belegung: EASY9005SM und PLOOM haben die HERMES-Belegung
(`easy_hood`), EASY HCM, ECCO HCM und SOLO HCM die HCM-Belegung. Dann reicht es, Produkt-ID
oder Muster am bestehenden Profil zu ergänzen.

### 2. Profil anlegen

Neuer Schlüssel in `KNOWN_DEVICES` (`device_types.py`), Aufbau wie bei den vorhandenen
Profilen. Gekürztes Beispiel (FLAT):

```python
"flat_hood": {
    "model_id": "luoxakxm2vm9azwu",
    "category": CATEGORY_HOOD,
    "name": "KKT Kolbe FLAT Hood",
    "product_names": ["luoxakxm2vm9azwu", "KKT Kolbe FLAT"],
    "device_ids": ["bff904d332b57484da1twc"],
    "device_id_patterns": ["bff904d332b57484da"],
    "platforms": ["fan", "light", "switch", "sensor", "select", "number", "scene"],
    "data_points": {1: "switch", 4: "light", 6: "switch_lamp", 10: "fan_speed_enum", 13: "countdown"},
    "entities": {
        "fan": {"dp": 10, "speeds": ["off", "low", "middle", "high", "strong"]},
        "light": [{"dp": 4, "name": "Light"}],
        "switch": [
            {"dp": 1, "name": "Power", "device_class": "switch"},
            {"dp": 6, "name": "Filter Cleaning Reminder", "advanced": True, "entity_category": "diagnostic"},
        ],
        "number": [
            {"dp": 13, "name": "Timer", "min": 0, "max": 60, "unit": UnitOfTime.MINUTES, "device_class": "duration"},
        ],
    },
},
```

- `name` ist englisch und stabil; daraus entstehen Unique-ID und `translation_key`.
- Ungeprüfte DPs mit `"advanced": True` anlegen und im Kommentar als ungeprüft markieren.
- Licht mit Farbvorgaben: `effect_dp`, `effect_numeric`, `effect_offset`, `effects`. RGB-Streifen,
  dessen DP zugleich an/aus ist: `mode_power`, `off_mode`, `default_mode`, ggf. `base_light_dp`.
- Kochfeld-Zonen in einem Bitfeld-DP: `zone`, `zones_dp`, `num_zones`. Schreiben übernimmt
  `bitfield_utils.py`; es lehnt unbekannte oder nicht lesbare Werte ab.
- Erkennung: `product_names` und `device_id_patterns` reichen meist. Sonderfälle nach Kategorie
  und Name stehen in `helpers/device_detection.py`.

### 3. Übersetzungen und Icons

- Name jeder neuen Entität in `strings.json`, `translations/en.json` und
  `translations/de.json` (gleiche Schlüssel), Modell-Label für die Modellauswahl ebenso.
- Zustandsabhängige Icons in `icons.json`; dann im Profil kein festes Icon setzen.

### 4. Tests und Doku

```bash
pytest tests/test_entity_naming.py tests/test_translations.py tests/test_device_detection.py -q
pytest tests/ -q -p no:cacheprovider
```

- Erkennung über Produkt-ID und Geräte-ID-Muster testen.
- DP-Tabelle in `known_configs/<MODELL>_datenpunkte.md` mit Quelle.
- Geräteliste in der README und Eintrag unter `## [Unreleased]` im CHANGELOG. Klar schreiben,
  wenn das Profil noch nicht an einem echten Gerät getestet ist.

## Debuggen

- Debug-Protokoll: **Einstellungen → Geräte & Dienste → KKT Kolbe → ⋮ →
  Debug-Protokollierung aktivieren** oder `custom_components.kkt_kolbe: debug` unter `logger:`.
- Die Diagnose zeigt die echten DP-Werte; dort sieht man, welche DPs ein Gerät überhaupt meldet.
- Viele Firmwares lassen RAW-DPs (Kochfeld 161 bis 167) aus der Statusantwort weg. Die
  Integration fordert fehlende DPs per UPDATEDPS an, höchstens einmal pro Minute.
- RGB-, Helligkeits- und Szenen-DPs der Hauben kennt die Tuya-Cloud nicht (Fehler 2008); sie
  gehen nur lokal.

## Quellen

- [Home Assistant Developer Docs](https://developers.home-assistant.io/)
- [Integration Quality Scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/)
- [tinytuya](https://github.com/jasonacox/tinytuya)
- [Tuya Developer Docs](https://developer.tuya.com/en/docs/iot/)
