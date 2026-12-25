# Home-Assistant-Versionen

Welche Home-Assistant-Änderungen die Integration betreffen und welche Mindestversion gilt.

---

## Für diese Integration relevante Änderungen

Ältere Versionen als die Mindestversion spielen keine Rolle mehr und sind hier nicht mehr aufgeführt.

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

## Wo die Mindestversion steht

Die Mindestversion steht in `hacs.json` (nicht in `manifest.json`):

```json
{
  "name": "KKT Kolbe Integration",
  "homeassistant": "2026.9.0",
  "zip_release": true,
  "filename": "kkt_kolbe.zip"
}
```

Ist die installierte Home-Assistant-Version älter, bietet HACS das Update nicht an.

---

## Referenzen

- [Integration Manifest Docs](https://developers.home-assistant.io/docs/creating_integration_manifest/)
- [HACS: hacs.json](https://hacs.xyz/docs/publish/start/#hacsjson)
- [Entity Documentation](https://developers.home-assistant.io/docs/core/entity/)
- [Sensor Entity Docs](https://developers.home-assistant.io/docs/core/entity/sensor/)
- [DataUpdateCoordinator](https://developers.home-assistant.io/docs/integration_fetching_data/)

---

*Letzte Aktualisierung: Dezember 2026*
