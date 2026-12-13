---
name: ha-version-bump
description: Mindestversion von Home Assistant bzw. das Testpaket pytest-homeassistant-custom-component anheben und Deprecations der neuen HA-Versionen einarbeiten. Nutzen bei Dependabot-PRs für das Testpaket oder neuen HA-Releases.
---

# Home Assistant / Testpaket anheben

## 1. Stand ermitteln (immer live nachsehen, nicht aus dem Gedächtnis)
- Aktuelle HA-Version und neueste `pytest-homeassistant-custom-component` auf PyPI; das
  Testpaket pinnt genau eine HA-Version (0.13.375 = HA 2026.10.4).
- Developer-Blog (developers.home-assistant.io/blog) der Versionen zwischen Testpaket und
  Ziel lesen: Deprecations, neue Pflicht-APIs, Python-Mindestversion.

## 2. Anheben
- `requirements_test.txt`: Testpaket. Mindestversion in `hacs.json` (`homeassistant`)
  nur anheben, wenn Code neue APIs braucht; dann auch Diagnose/README und CHANGELOG
  („Mindestversion jetzt …“). Python-Version in `pyproject.toml` (`requires-python`,
  ruff `target-version`, mypy `python_version`) und in allen drei Workflows gemeinsam.
- Wird die Mindestversion angehoben: `MIN_TEST_PACKAGE` im Job `test-minimum`
  (`validate.yml`) auf das Testpaket setzen, das genau diese HA-Version pinnt
  (PyPI `requires_dist` der Paketversionen prüfen).
- Dependabot ignoriert `zeroconf`; Testabhängigkeiten werden gruppiert.

## 3. Bekannte Umstellungen (schon erledigt, nicht rückgängig machen)
- 2026.3: lokale Brand-Bilder in `brand/` werden angezeigt (HA bevorzugt sie).
- 2026.8: `DeviceEntry.config_entry_id`, `async_get_device_by_identifier()`.
- 2026.9: probatio statt voluptuous (direkt `probatio` importieren).
- 2026.11: Karten zeigen „Gerätename + Entitätsname“ → Hauptentität mit `name=None`.
- 2026.12: Update-Listener + `async_update_reload_and_abort` ist ein Fehler →
  `OptionsFlowWithReload`, kein Update-Listener.
- Config Subentries (Konto + Geräte) sind seit 4.13.0 im Einsatz.

## 4. Prüfen
- ruff, mypy strict, ganze Testsuite; Log der Tests nach `DeprecationWarning`/„will stop
  working in“ durchsuchen und die Funde mit beheben.
- `docs/HA_VERSION_FEATURES.md` und Baseline-Abschnitt in `CLAUDE.md` nachziehen.
