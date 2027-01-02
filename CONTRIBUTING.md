# Beitragen

Danke für dein Interesse! Am meisten helfen **Tests an echter Hardware**: Viele Geräteprofile
sind aus Tuya-Daten gebaut und noch nicht an einem echten Gerät geprüft.

## Fehler melden

[Bug Report](https://github.com/moag1000/HA-kkt-kolbe-integration/issues/new?template=bug_report.yml)
mit Home-Assistant-Version, Integrationsversion, Modell, Einrichtungsweg und dem
Diagnose-Download des Geräts (Geräteseite → ⋮ → Diagnose herunterladen). Hilfe zur Selbsthilfe:
[TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## Neues Gerät

[Geräteanfrage](https://github.com/moag1000/HA-kkt-kolbe-integration/issues/new?template=new_device.yml)
erstellen. Am einfachsten richtest du das Gerät über SmartLife mit dem ähnlichsten Modell ein
und hängst die Diagnose an; sie enthält Produkt-ID, Kategorie und alle Datenpunkt-Werte. Noch
besser zusätzlich: „Query Things Data Model“ aus der Tuya IoT Platform
(**Cloud → API Explorer → Device Management → Query Things Data Model**), dort stehen auch
Wertebereiche und Enum-Werte.

Vor dem Einfügen entfernen: Local Key, volle Geräte-ID, IP-Adressen und Standort (`lat`, `lon`).

Ältere KKT-Hauben (FREE, HERMES RGBW) nutzen Hekr/WISEN statt Tuya und passen nicht in diese
Integration.

## Code beitragen

```bash
git clone https://github.com/moag1000/HA-kkt-kolbe-integration.git
cd HA-kkt-kolbe-integration
uv venv -p 3.14 && source .venv/bin/activate
uv pip install -r requirements_test.txt "mypy>=2.4" ruff

ruff check custom_components/ && ruff format --check custom_components/
mypy custom_components/kkt_kolbe
pytest tests/ -q -p no:cacheprovider --cov=custom_components/kkt_kolbe
```

Alles auf einmal, auch gegen die Mindestversion und in eigenen Umgebungen: `scripts/ci`.

Die CI prüft dasselbe (ruff, mypy strict, pytest gegen die getestete und die minimale
Home-Assistant-Version, hassfest, HACS).

- Kleine PRs, die Vorlage ausfüllen. Bei Kochfeld-Änderungen den Abschnitt dazu ernst nehmen.
- Tests mit echten Config Entries (`MockConfigEntry` und echtes Setup), nicht nur Mocks.
- Jede sichtbare Änderung kommt auf Deutsch unter `## [Unreleased]` in `CHANGELOG.md`.
- `strings.json`, `translations/en.json` und `translations/de.json` haben dieselben Schlüssel.
- Unique-IDs nie ändern ohne Migration der Entity Registry.

Aufbau des Codes und wie ein neues Geräteprofil entsteht: [docs/DEVELOPER_GUIDE.md](docs/DEVELOPER_GUIDE.md).
Ausführliche Regeln: [CLAUDE.md](CLAUDE.md).

## Kochfeld-Code

Sicherheit geht vor. Keine Entität und keine Action darf eine Zone unbeabsichtigt einschalten.
Werte und Zonennummern werden geprüft, und auf einen Bitfeld-Datenpunkt wird nur geschrieben,
wenn sein aktueller Wert bekannt und lesbar ist.

## Kontakt

- **Issues:** Fehler, Geräte, Ideen
- **Sicherheitsprobleme:** nicht öffentlich, siehe [SECURITY.md](SECURITY.md)
