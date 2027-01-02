# CLAUDE.md – KKT Kolbe Integration

Arbeitswissen für Claude (und Menschen) zu dieser Custom Integration. Gilt zusammen mit
den Skills unter `.claude/skills/`. Stand: 4.13.4 (Januar 2027).

## Projekt in Kürze

- Home-Assistant-Custom-Integration `kkt_kolbe` für KKT-Kolbe-Hauben, -Kochfelder und
  -Öfen auf Tuya-Basis. Verteilung über HACS (`zip_release`, `kkt_kolbe.zip`).
- Verbindungswege: lokal (tinytuya, Protokoll 3.3/3.4/3.5), SmartLife-Cloud
  (`tuya-device-sharing-sdk`, QR-Login), Tuya IoT Platform (eigener Client in
  `api/tuya_cloud_client.py`) und Hybrid (lokal mit Cloud-Fallback).
- Kommunikation mit dem Maintainer (Michel, `moag1000`) auf **Deutsch**. CHANGELOG,
  PR-Beschreibungen und Release-Notes auf Deutsch; Code, Kommentare und Commit-Betreffs
  dürfen Englisch sein.
- Viele Geräteprofile sind nicht an echter Hardware geprüft. Michels eigenes Gerät ist eine
  HERMES & STYLE (`hermes_style_hood`). Ungeprüftes in CHANGELOG/PR immer so benennen.

## Baseline (bei Änderungen hier mitziehen)

- Mindestversion Home Assistant **2026.9.0** (`hacs.json`), Python **3.14**.
- Tests gegen `pytest-homeassistant-custom-component==0.13.375` (= HA 2026.10.4). Das
  Paket pinnt HA; Mindestversion in `hacs.json` und Testpaket gemeinsam anheben
  (Skill `ha-version-bump`). Ein zweiter CI-Job (`test-minimum` in `validate.yml`)
  testet gegen die Mindestversion (`MIN_TEST_PACKAGE` 0.13.363 = HA 2026.9.0).
- CI: `lint.yml` (ruff check + ruff format --check, mypy **strict**), `validate.yml`
  (JSON/YAML, HACS, hassfest, pytest mit Coverage), `release.yml` (baut das HACS-Zip beim
  veröffentlichten Release, Tag muss gleich `manifest.json`-Version sein).
- Dependabot (`.github/dependabot.yml`): Actions und pip, pip-Updates gruppiert,
  `zeroconf` ignoriert (kommt über HA).
- Admin-Actions: `update_local_key` (ändert Zugangsdaten) nur für Administratoren.
- Config Entry **VERSION 3, MINOR_VERSION 1**. Nach der Migration auf 3 startet keine
  ältere Version mehr (Downgrade-Schutz in `async_migrate_entry`).

## Lokal testen

```bash
uv venv -p 3.14 && source .venv/bin/activate
uv pip install -r requirements_test.txt "mypy>=2.4" ruff
ruff check custom_components/ && ruff format --check custom_components/
mypy custom_components/kkt_kolbe
pytest tests/ -q -p no:cacheprovider --cov=custom_components/kkt_kolbe
```

Vor jedem Merge: `scripts/ci` (alles oben plus Tests gegen die Mindestversion). Ist es grün, wird
gepusht und gemergt, ohne auf GitHub zu warten; hassfest und HACS prüft GitHub danach auf `main`.
`MIN_TEST_PACKAGE` steht dort und in `validate.yml`, beide gemeinsam anheben.

Nach einem Fehlschlag nur die betroffenen Tests erneut laufen lassen (`pytest tests/test_x.py -k name`).

## Architektur (die Stellen, an denen man sich verläuft)

- **Geräteprofile**: `device_types.py` → `KNOWN_DEVICES` ist die einzige Quelle für
  Modelle, DPs und Entitäten. Erkennung (Produkt-ID, Geräte-ID-Muster, Produktname,
  UDP-Produkt-Key) läuft zentral über `helpers/device_detection.py`, nicht in den Flows.
- **DeviceContext** (`device_context.py`): Ein Gerät ist entweder ein eigener Config Entry
  (manuell, IoT Platform) oder ein **Config Subentry** eines SmartLife-Kontos. Setup,
  Plattformen, Services, Diagnose und Repairs arbeiten nur über `DeviceContext`.
  `DeviceContext.entry_id` ist bei migrierten Geräten die **alte** Eintrags-ID
  (`legacy_entry_id`), damit Unique-IDs stabil bleiben.
- **Unique-IDs**: `entity_unique_id()` in `base_entity.py`,
  `{entry_id}_{platform}_dp{dp}[_zone{n}]_{englischer Profilname}`. Nie ändern ohne
  Registry-Migration.
- **Laufzeitdaten** nur in `entry.runtime_data` bzw. `DeviceContext.runtime_data`, kein
  `hass.data[DOMAIN]`.
- **Coordinatoren**: `coordinator.py` (lokal) und `hybrid_coordinator.py` (SmartLife,
  IoT, Hybrid). Beide haben `async_reconnect()`. Fehlgeschlagene Abrufe werfen
  `UpdateFailed`, nie alte Daten als Erfolg zurückgeben.
- **Offline in der Cloud**: Die SmartLife-Cloud liefert auch für Offline-Geräte einen Status (alt oder
  leer). `async_get_device_status` wirft deshalb bei `device.online is False`. Die IoT-Platform-Antwort
  (`shadow/properties`) enthält kein Online-Feld, dort fehlt diese Prüfung noch.
- **Verfügbarkeit melden**: Beide Coordinatoren laufen mit `always_update=False`. HA benachrichtigt Entitäten
  nur beim ersten Fehlschlag oder bei neuen Daten. Wechselt `device_state` später auf `UNREACHABLE`, muss der
  Coordinator selbst `async_update_listeners()` aufrufen. Verfügbarkeit immer im State-Machine-Test prüfen
  (`tests/test_unavailable_entities.py`), nicht nur am Coordinator.
- **Schreiben**: immer über `pending_writes.async_write_dp()`. Der Overlay gilt pro Gerät
  und DP (8 s TTL) und wird von allen Entitäten über `effective_dps()` gelesen. Keine
  eigene optimistische Logik pro Entität.
- **Lokale Anfragen**: tinytuya ordnet Antworten keiner Anfrage zu, es liefert die nächste Nachricht vom
  Socket. Jeder Aufruf läuft deshalb über `_async_device_call()`, das wartende Frames vorher liest und als
  Push weiterreicht. `async_set_dp()` liest den Wert nach, wenn die Antwort ihn nicht bestätigt, und wirft
  nach zwei Versuchen `KKTDataPointError`. DPs, die von selbst zurückfallen (Filter-Reset), stehen in
  `momentary_dps`.
- **Kochfeld-Bitfelder** (`bitfield_utils.py`): Ein DP (z. B. 162) enthält alle Zonen.
  Schreiben nur auf einen gemeldeten, dekodierbaren Wert; sonst ablehnen statt auf
  ein leeres Feld zu schreiben. Wertebereich und Zonennummer prüfen.
- **Local Key** immer über `helpers/local_key.py` schreiben (Setup liest `access_token`
  vor `local_key`). Den Key nie loggen, auch nicht kodiert.
- **Flows**: `config_flow.py` dünn, Logik in `flows/` (`local`, `smartlife`, `iot`,
  `manage`, `options`, `subentry`, `common`). Menüs statt „Zurück“-Checkboxen,
  `async_show_progress` für Wartezeiten. Kein Update-Listener (`OptionsFlowWithReload`,
  Reload am Konto über `SIGNAL_CONFIG_ENTRY_CHANGED` wenn sich Subentries ändern).
- **Discovery**: UDP 6666/6667/7000 (inkl. aktiver 3.5-Probe, Dekodierung über
  `tinytuya.decrypt_udp`) plus HAs eigenes Zeroconf aus `manifest.json`
  (`async_step_zeroconf` → `async_record_mdns_device`). Keinen eigenen mDNS-Browser starten.
- **Actions** werden in `async_setup` registriert, haben Schemas und `target`. Sie finden
  Entitäten über die Unique-ID aus dem Profil, nie über Textsuche in `entity_id`.
- **Diagnose** zeigt echte DP-Werte, Produkt-ID, Kategorie; Secrets, Tokens, Local Key und
  IPs über `async_redact_data` entfernen.

## Übersetzungen und Namen

- `strings.json`, `translations/en.json` und `translations/de.json` haben dieselben
  Schlüssel und Platzhalter (Tests in `test_translations.py`, `test_entity_naming.py`,
  `test_exception_translations.py`; `check_flow_translations` in `conftest.py` prüft jedes
  Flow-Ergebnis).
- Jede Entität hat `has_entity_name=True` und einen `translation_key`
  (Standard: `slugify(name)`). Fehlt die Übersetzung, heißt die Entität nur wie das Gerät.
- Die Hauptentität (Lüfter der Haube) hat `name=None`.
- Icons kommen aus `icons.json` (zustandsabhängig); im Code kein festes Icon setzen, wenn
  `icons.json` den Schlüssel hat.
- Brand-Bilder liegen in `custom_components/kkt_kolbe/brand/` (offizielles KKT-Logo aus dem
  Brands-Repo, plus `dark_logo.png`). HA bevorzugt lokale Brand-Bilder.

## Gerätewissen, das nicht im Code steht

- HERMES & STYLE: Licht DP 4 (+ Helligkeit DP 5). RGB-Streifen DP 101 = an/aus plus
  Farbvorgabe (0 = aus), DP 102 Helligkeit (experimentell). RGB reagiert nur mit DP 4 an,
  deshalb schaltet das RGB-Licht DP 4 zuerst ein (`base_light_dp`). DP 6 ist die
  Filterreinigungs-Erinnerung, nicht umbelegen.
- EASY9005SM und PLOOM haben HERMES-Belegung (`easy_hood`); EASY HCM hat eigene Belegung
  (`easy_hcm_hood`, DPs aus make-all/tuya-local#5332, ungeprüft).
- Viele Firmwares lassen RAW-DPs (Kochfeld 161–167) aus der lokalen Statusantwort weg;
  die Integration fordert fehlende DPs per UPDATEDPS an (max. 1×/Minute).
- Ältere KKT-Hauben (FREE, HERMES RGBW) nutzen Hekr/WISEN statt Tuya und gehören nicht hierher.
- DP-Sammlungen: `known_configs/` (pro Modell). Alte Pläne liegen in `docs/archive/` und sind nicht mehr aktuell.
- Tuya-IoT-Fehlercodes: 1010/1011/1012 = Token abgelaufen/ungültig → erneuern und einmal
  wiederholen; 1110/1113/1199 = Rate-Limit; 28841004/28841104 = Kontingent (1 h Pause);
  1004 = Signatur falsch (Token-Erneuerung nie mit altem Token signieren).

## Arbeitsweise im Repo

- Kleine, prüfbare PRs; Tests mit echten Config Entries (`MockConfigEntry` + echtes Setup)
  statt nur Mocks. Bei Migrationen realistische alte Einträge nachbauen und Entity-/Unique-IDs,
  Namen, Bereiche und Deaktivierungen prüfen.
- Jede nutzer­sichtbare Änderung kommt unter `## [Unreleased]` in `CHANGELOG.md`
  (Deutsch, Keep a Changelog, aus Nutzersicht erklärt: was war kaputt, was ist jetzt).
- PR-Vorlage `.github/PULL_REQUEST_TEMPLATE.md` ausfüllen, Abschnitt „Bei Kochfeld-Änderungen“ ernst nehmen.
- Merge: Michel erlaubt dauerhaft „merge when green“. Issues #6, #9, #10 nicht ohne Rückfrage schließen.
- Releases: Skill `kkt-release`. Tags und GitHub-Releases kann eine Cloud-Session nicht
  anlegen (403); Michel veröffentlicht über einen vorausgefüllten `releases/new`-Link.
- Vor einer Prüfung auf bekannte Fehlermuster: Skill `ha-integration-audit`.
- Neues Gerät: Skill `kkt-add-device`.
