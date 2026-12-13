# Home Assistant Version Features Reference

Diese Dokumentation enthält alle relevanten Home Assistant Features und wann sie eingeführt wurden.
Wird verwendet um die Mindestversion der Integration schrittweise anzuheben.

---

## Feature Timeline

### Home Assistant 2024.1
- **Valve Entity Type** - Neuer Entity-Typ für Ventile
- **Entity Registry Improvements** - Bessere Entity-Verwaltung

### Home Assistant 2024.2
- **Icon Translations** - Icons via `icons.json` statt Property-Methoden
- **More Voice Features** - Verbesserte Sprachsteuerung

### Home Assistant 2024.4
- **Labels/Categories** - Entities können kategorisiert werden
- **Organize Features** - Bessere Organisation von Entities

### Home Assistant 2024.5
- **Smaller Core** - Performance-Verbesserungen
- **Entity Descriptions** - Dataclass-basierte Entity-Definitionen

### Home Assistant 2024.6
- **Model IDs for Devices** - `model` Feld für Geräte
- **Visibility Options** - Entities können versteckt werden
- **Extra State Attributes Deprecation** - Start der Deprecation (entfernt in 2024.12)
- **`_unrecorded_attributes`** - Attribute von DB-Recording ausschließen

### Home Assistant 2024.8
- **Services renamed to Actions** - Terminologie-Änderung
- **Multi-press Events** - Separate Event-Typen für Mehrfach-Klicks
- **Beautiful Badges** - Neue Dashboard-Badges

### Home Assistant 2024.10
- **Button Entity Classification** - `IDENTIFY` Buttons müssen `DIAGNOSTIC` sein
- **Matter 1.3 Power/Energy Sensors** - Neue Sensor-Typen
- **Calories Unit** - Neue Einheit für Energie-Entities

### Home Assistant 2024.11
- **Config Flow Improvements** - Bessere Fehlerbehandlung
- **Coordinator Improvements** - Performance-Optimierungen

### Home Assistant 2024.12
- **Extra State Attributes Removed** - Deprecated Attributes entfernt
- **Scene Improvements** - Bessere Szenen-Unterstützung

### Home Assistant 2025.1 - 2025.5
- **`suggested_display_precision`** - Default-Präzision für Sensoren basierend auf Device Class
- **`has_entity_name = True`** - Pflicht für neue Integrationen
- **Translation Key Improvements** - Bessere Übersetzungsunterstützung

### Home Assistant 2025.6 - 2025.11
- **DataUpdateCoordinator Backoff** - `retry_after` Parameter für Rate-Limiting
- **OAuth2 Error Handling** - `ImplementationUnavailableError` Exception
- **Store Serialization Control** - `serialize_in_event_loop` Parameter

### Home Assistant 2025.12
- **Labs Framework** - Experimentelle Features für User aktivierbar
- **Service Translation Placeholders** - Dynamische Service-Beschreibungen
- **Purpose-Specific Triggers** - Spezifische Trigger für Automationen
- **Energy Dashboard Power Sensors** - Echtzeit-Power neben Energy

---

### Home Assistant 2026.x (für diese Integration relevant)
- **2026.3** - Lokale Brand-Bilder (`custom_components/<domain>/brand/`) werden angezeigt und haben Vorrang
- **2026.8** - Device Registry: `DeviceEntry.config_entry_id`, `async_get_device_by_identifier()` statt `async_get_device()`
- **2026.9** - Schema-Validierung mit [probatio](https://developers.home-assistant.io/blog/2026/09/30/probatio-validation-engine) statt voluptuous; Python 3.14
- **2026.11** - Karten zeigen „Gerätename + Entitätsname“: Hauptentität eines Geräts mit `name=None`
- **2026.12** - Config-Entry-Update-Listener zusammen mit `async_update_reload_and_abort` bzw. `_abort_if_unique_id_configured(updates=...)` ist ein Fehler → `OptionsFlowWithReload`
- **Config Subentries** - Konto als Eintrag, Geräte als Untereinträge (in dieser Integration seit 4.13.0, Config Entry Version 3)

---

## Versionsgeschichte der Mindestversion

Die frühere schrittweise Planung (Phasen v3.0 bis v3.4) ist abgeschlossen.

| Integration | Mindestversion HA | Python |
|-------------|-------------------|--------|
| bis 4.8.0 | 2025.12 | 3.13 |
| ab 4.9.0 | 2026.9.0 | 3.14 |

Aktueller Stand und Vorgehen beim Anheben: `CLAUDE.md` (Abschnitt „Baseline“) und
`.claude/skills/ha-version-bump/SKILL.md`. Die Mindestversion steht in `hacs.json`, das
Testpaket `pytest-homeassistant-custom-component` in `requirements_test.txt` pinnt die
getestete HA-Version.

---

## Syntax für manifest.json

```json
{
  "domain": "kkt_kolbe",
  "name": "KKT Kolbe Integration",
  "homeassistant": "2024.6.0",
  "version": "3.0.0",
  ...
}
```

Wenn die HA-Version niedriger ist als die Mindestversion:
- HACS zeigt Warnung an
- Installation/Update wird blockiert
- User muss erst HA aktualisieren

---

## Referenzen

- [Integration Manifest Docs](https://developers.home-assistant.io/docs/creating_integration_manifest/)
- [Entity Documentation](https://developers.home-assistant.io/docs/core/entity/)
- [Sensor Entity Docs](https://developers.home-assistant.io/docs/core/entity/sensor/)
- [DataUpdateCoordinator](https://developers.home-assistant.io/docs/integration_fetching_data/)

---

*Letzte Aktualisierung: Dezember 2026*
