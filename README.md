# KKT Kolbe Home Assistant Integration

<div align="center">
  <img src="./icon.png" alt="KKT Kolbe Logo" width="128" height="128">

  **Home Assistant Integration für KKT Kolbe Küchengeräte**

  [![GitHub Release][releases-shield]][releases]
  [![HACS][hacsbadge]][hacs]
  [![License][license-shield]][license-url]
  [![Validate][validate-shield]][validate]
  [![Commit Activity][commits-shield]][commits]

  [![Buy Me A Coffee][coffee-shield]][coffee]

  *Dunstabzugshauben, Induktionskochfelder und Backöfen lokal steuern*
</div>

---

## Highlights

- **Lokal + Cloud** - lokale Tuya-Steuerung, SmartLife-Cloud als Fallback. Änderungen am Gerät erscheinen per Push, nicht erst bei der nächsten Abfrage
- **Kein Developer Account nötig** - Setup via SmartLife/Tuya Smart App; alle Geräte eines Kontos stehen unter einem Eintrag
- **Ehrlicher Zustand** - fällt ein Gerät aus, wird es „nicht verfügbar“, statt alte Werte zu zeigen ([mehr dazu](#wenn-ein-gerät-ausfällt))
- **Timer mit Endzeit** - der Sensor „Timer endet“ zeigt im Dashboard einen laufenden Countdown und taugt als Auslöser
- **Geräte-Ereignisse** - eigene Event-Entity pro Gerät: Verbindung verloren/wieder da, Wechsel lokal ↔ Cloud, Timer abgelaufen, Filterreinigung fällig, Fehler an Kochzone, plus Blueprint für Push-Benachrichtigungen
- **Actions mit Antwort** - `get_connection_status` und `get_firmware_info` liefern ihr Ergebnis per `response_variable` direkt an Skripte
- **Home Assistant 2026.x** - ab 2026.9, ohne Warnungen mit 2026.12

Was sich zuletzt geändert hat, steht im [Changelog](CHANGELOG.md).

> **Hinweis:** Diese Integration wurde mit [Claude Code](https://claude.ai/code) entwickelt. Der Quellcode ist vollständig einsehbar. Verwendung auf eigene Verantwortung.

---

## Quick Start

```
1. SmartLife/Tuya Smart App installieren → KKT-Gerät hinzufügen
2. App: Ich → Einstellungen → Konto und Sicherheit → User Code kopieren
3. Home Assistant: Integration hinzufügen → "KKT Kolbe"
4. User Code eingeben → QR-Code mit App scannen → Fertig!
```

**[Ausführliche Anleitung →](docs/SMARTLIFE_SETUP.md)**

---

## Unterstützte Geräte

### Dunstabzugshauben

| Modell | Lüfter | Licht | RGB | Timer | Status |
|--------|--------|-------|-----|-------|--------|
| **HERMES & STYLE** | 4 Stufen | Helligkeit | 10 Modi | ✅ | ✅ Getestet |
| **HERMES** | 4 Stufen | Helligkeit | 10 Modi | ✅ | ✅ Verfügbar |
| **ECCO HCM** | 9 Stufen | Multi | 4 Modi | ✅ | ✅ Verfügbar |
| **SOLO HCM** | 9 Stufen | Multi | 4 Modi | ✅ | ✅ Verfügbar |
| **EASY / PLOOM** | 9 Stufen | ✅ | 10 Modi | ✅ | ✅ Verifiziert (Issue #5, #8) |
| **EASY HCM** | 9 Stufen | Multi | 4 Modi | ✅ | 🧪 Ungetestet |
| **FLAT** | 4 Stufen | ✅ | - | ✅ | ✅ Verfügbar |

EASY9005SM (90cm) ist HERMES-basiert mit 9 Lüfterstufen, PLOOM6005 (G/M/S) nutzt dieselben DPs. EASY909SHCM (90cm) und EASY609SHCM (60cm) gehören zur HCM-Familie wie ECCO/SOLO (Produkt-ID `xfw4ckzxljs4ncta`).

### Induktionskochfeld

| Modell | Zonen | Features | Status |
|--------|-------|----------|--------|
| **IND7705HC** | 5 | Leistung 0-25, Timer, Kerntemperaturfühler, Boost, Flex, BBQ | ✅ Getestet |

### Backofen

| Modell | Features | Status |
|--------|----------|--------|
| **EB8313HC** | Programm (f1-f10, p1-p8), Temp 35-250°C, Timer, Tür-Sensor | ⚡ DPs bekannt, Integration ungetestet |

EB8313HC: Product Key `be8ooigdvjvy1q4a`, Protocol 3.4, DPs 101-120. DPs ermittelt von @Lucky-ESA (Issue #6) aus echtem Gerät. Integration implementiert aber noch nicht End-to-End getestet — Tester willkommen!

#### Weitere Backöfen (Tester gesucht)

| Modell | WiFi | Status |
|--------|------|--------|
| **EB8317HC** | Tuya/SmartLife | Vermutlich identisch mit EB8313HC - Tester gesucht |
| **EB8313ED** | Tuya/SmartLife, Kerntemperaturfühler | DPs unbekannt - Tester gesucht |

Falls du einen dieser Backöfen besitzt, hilf uns die korrekten DPs zu ermitteln:
[Issue erstellen](https://github.com/moag1000/HA-kkt-kolbe-integration/issues/new?template=new_device.yml)

### Weitere Geräte gesucht

Hast du ein KKT Kolbe Gerät mit WiFi das hier nicht aufgeführt ist?
[Issue erstellen](https://github.com/moag1000/HA-kkt-kolbe-integration/issues/new?template=new_device.yml)

---

## Installation

### Via HACS (Empfohlen)

1. HACS → Integrations → ⋮ → Custom repositories
2. URL: `https://github.com/moag1000/HA-kkt-kolbe-integration`
3. Kategorie: Integration → Installieren → Neustarten

### Manuell

1. Neuestes [Release](https://github.com/moag1000/HA-kkt-kolbe-integration/releases) herunterladen
2. Ordner `custom_components/kkt_kolbe/` nach `config/custom_components/kkt_kolbe/` kopieren
3. Home Assistant neu starten

---

## Setup-Methoden

| Methode | Developer Account | Schwierigkeit | Empfohlen |
|---------|-------------------|---------------|-----------|
| **SmartLife QR-Code** | Nein | Einfach | ✅ |
| IoT Platform API | Ja | Mittel | - |
| Manual (tinytuya) | Nein | Schwer | - |

**[SmartLife Setup →](docs/SMARTLIFE_SETUP.md)** | **[tinytuya Guide →](known_configs/tinytuya_cloud_api_guide.md)** | **[Developer Guide →](docs/DEVELOPER_GUIDE.md)**

---

### Optionen und Änderungen nach dem Setup

Am Gerät unter **⋮ → Neu konfigurieren**:

| Einstellung | Wirkung |
|-------------|---------|
| Adresse und Local Key | IP-Adresse und Local Key ändern, Verbindung wird vorher getestet |
| Modell | Anderes Geräteprofil wählen, falls die Erkennung falsch lag |
| Erweiterte Entitäten | Zusätzliche Entitäten wie Lüfterstufe als Auswahl, RGB-Modus, Filterstatus (Standard: an) |
| Lüfter beim Einschalten aus lassen | Nur Hauben: Einschalten von Licht oder Haube startet den Lüfter nicht mit |

Am SmartLife-Konto: **Gerät hinzufügen** für weitere Geräte, **Neu konfigurieren** für eine neue
Anmeldung.

### Wie die Daten aktualisiert werden

- **Lokal:** Das Gerät meldet Änderungen sofort über die offene Verbindung (Push), zusätzlich fragt
  die Integration alle 30 Sekunden ab.
- **SmartLife-Cloud:** Änderungen kommen per MQTT-Push der Tuya-Cloud, dazu eine Abfrage alle 30
  Sekunden.
- **Tuya IoT Platform:** Abfrage alle 30 Sekunden.
- Nach einem Befehl zeigt Home Assistant den neuen Wert sofort an, bis das Gerät ihn bestätigt
  (höchstens 8 Sekunden).

### Entfernen

1. **Einstellungen → Geräte & Dienste → KKT Kolbe**, am Eintrag **⋮ → Löschen**. Bei einem
   SmartLife-Konto lässt sich auch nur ein einzelnes Gerät darunter löschen.
2. Für die komplette Deinstallation danach in HACS **KKT Kolbe Integration → ⋮ → Entfernen** und
   Home Assistant neu starten.

---

## Voraussetzungen

| Komponente | Version |
|------------|---------|
| Home Assistant | ≥ 2026.9.0 |
| Python | ≥ 3.14 (bringt Home Assistant 2026.x mit) |

---

## Wenn ein Gerät ausfällt

Verliert ein Gerät WLAN oder Strom, versucht die Integration zuerst die lokale Verbindung und dann die SmartLife-Cloud.

- **Kurze Aussetzer** überbrückt sie mit den letzten Werten.
- **Bleibt das Gerät weg**, werden Licht, Lüfter, Zonen und die übrigen Entitäten `unavailable` („nicht verfügbar“). Mit SmartLife-Konto dauert das rund 90 Sekunden, bei rein lokaler Verbindung länger, weil die Abstände zwischen den Versuchen wachsen.
- **Kommt es zurück**, sind auch die Entitäten von selbst wieder da. Schneller geht es mit dem Button „Neu verbinden“.
- **Immer sichtbar** bleiben der Button „Neu verbinden“, der Verbindungsmodus und die „Geräte-Ereignisse“ (z. B. „Verbindung verloren“).

In Automationen also auch `unavailable` bedenken: „Licht ist nicht an“ stimmt auch, wenn die Haube gar nicht erreichbar ist.

> **Tuya IoT Platform:** Über ein eigenes Entwicklerkonto meldet die Cloud nicht, ob ein Gerät online ist. Dort können bei einem Ausfall alte Werte stehen bleiben.

---

## Automationen, Sprachsteuerung & KI

- **Geräte-Ereignisse:** Jedes Gerät hat eine Entity „Geräte-Ereignisse“ (`event.*`). In Automationen als Auslöser „Entität → Ereignis“ wählen, z. B. `timer_finished` für eine Benachrichtigung, wenn der Haubentimer abläuft (`timer_cancelled`, wenn er vorher beendet wurde, etwa durch Ausschalten). Fertig zum Import: Blueprint [Geräte-Ereignisse melden](blueprints/README.md).
- **Neu verbinden per Knopf:** Geräte mit lokaler Verbindung haben einen Button „Neu verbinden“ auf der Geräteseite, statt die Action `kkt_kolbe.reconnect_device` aufzurufen.
- **Actions mit Antwort:** `kkt_kolbe.get_connection_status` und `kkt_kolbe.get_firmware_info` geben ihr Ergebnis zurück:
  ```yaml
  - action: kkt_kolbe.get_connection_status
    response_variable: status
  - action: notify.notify
    data:
      message: "{{ status.statuses }}"
  ```
- **Alle Actions** mit Kurzbeschreibung: [docs/AUTOMATION_EXAMPLES.md](docs/AUTOMATION_EXAMPLES.md#actions-der-integration).
- **Assist / KI-Agents:** Haube, Licht und Lüfter lassen sich per Assist oder einem LLM-Agent steuern („Stell die Dunstabzugshaube auf Stufe 3“), wenn die Entities unter *Einstellungen → Sprachassistenten → Entitäten freigeben* freigegeben sind.

> ⚠️ **Sicherheit Kochfeld:** Gib Kochfeld-Entities (Zonen, Leistung, Timer, Hauptschalter) **nicht** für Sprachassistenten oder KI-Agents frei. Ein missverstandener Befehl darf keine Kochzone einschalten. Mehr dazu in [docs/COOKTOP_SAFETY.md](docs/COOKTOP_SAFETY.md).

---

## Dokumentation

| Thema | Link |
|-------|------|
| SmartLife Setup | [docs/SMARTLIFE_SETUP.md](docs/SMARTLIFE_SETUP.md) |
| Troubleshooting | [TROUBLESHOOTING.md](TROUBLESHOOTING.md) |
| Blueprints | [blueprints/README.md](blueprints/README.md) |
| Apple Home / Siri | [docs/HOMEKIT.md](docs/HOMEKIT.md) |
| Automationen und Actions | [docs/AUTOMATION_EXAMPLES.md](docs/AUTOMATION_EXAMPLES.md) |
| Kochfeld-Sicherheit | [docs/COOKTOP_SAFETY.md](docs/COOKTOP_SAFETY.md) |
| Entwickler-Leitfaden | [docs/DEVELOPER_GUIDE.md](docs/DEVELOPER_GUIDE.md) |
| Beitragen | [CONTRIBUTING.md](CONTRIBUTING.md) |
| Sicherheit | [SECURITY.md](SECURITY.md) |
| Alle Dokumente | [docs/README.md](docs/README.md) |
| Changelog | [CHANGELOG.md](CHANGELOG.md) |

---

## Bekannte Limitationen

- Lokale Steuerung braucht das Gerät im selben Netz; ohne lokale IP läuft alles über die SmartLife-Cloud
- RGB-, Helligkeits- und Szenen-DPs der Hauben gehen nur lokal (die Tuya-Cloud bietet sie nicht an)
- EASY9005SM: Die Szene „RGB aus“ schaltet das RGB-Licht nicht aus, die Farben funktionieren ([#45](https://github.com/moag1000/HA-kkt-kolbe-integration/issues/45))
- Die Action `kkt_kolbe.update_local_key` dürfen nur Administratoren ausführen
- Modell-spezifische Konfigurationen, Firmware-abhängige Data Points

---

## Entwicklung & Quellen

### Verwendete Bibliotheken

| Bibliothek | Zweck | Lizenz |
|------------|-------|--------|
| [tinytuya](https://github.com/jasonacox/tinytuya) | Tuya Local Protocol | MIT |
| [tuya-device-sharing-sdk](https://github.com/tuya/tuya-device-sharing-sdk) | SmartLife QR-Code Auth | MIT |
| [pycryptodome](https://github.com/Legrandin/pycryptodome) | Tuya Encryption | BSD |

### Referenzen & Inspiration

- [Home Assistant Developer Docs](https://developers.home-assistant.io/)
- [Home Assistant Core Integrations](https://github.com/home-assistant/core/tree/dev/homeassistant/components)
- [Tuya Official Integration](https://github.com/home-assistant/core/tree/dev/homeassistant/components/tuya)
- [LocalTuya](https://github.com/rospogrigio/localtuya) - Tuya Protocol Patterns
- [TuyaLocal](https://github.com/make-all/tuya-local) - Device Configurations
- [kkt-kolbe-oven](https://github.com/kingjeykey/kkt-kolbe-oven) von kingjeykey und still-happy - am echten EB8313HC getestete Backofen-Datenpunkte (Tür, Fernstart, fehlende Ist-Temperatur)
- [Naduras](https://github.com/Naduras) - Nachprüfen lokaler Schreibbefehle und saubere Zuordnung der Antworten (4.13.4)
- [tuya-local PR 4734](https://github.com/make-all/tuya-local/pull/4734) von kordek212 - SOLO-HCM-Profil, Abgleich in `known_configs/SOLO_HCM_datenpunkte.md`

### KI-Entwicklung

Diese Integration wurde vollständig mit **[Anthropic Claude](https://anthropic.com)** entwickelt:
- Architektur-Design und Code-Generierung
- Test-Erstellung und Dokumentation
- Code Reviews und Optimierungen

Der gesamte Quellcode ist Open Source und einsehbar.

---

## Contributing

- **Bug Reports**: [Issue erstellen](https://github.com/moag1000/HA-kkt-kolbe-integration/issues/new?template=bug_report.yml)
- **Feature Requests**: [Idee vorschlagen](https://github.com/moag1000/HA-kkt-kolbe-integration/issues/new?template=feature_request.yml)
- **Pull Requests**: Willkommen!
- **Hardware Tests**: Besonders wertvoll!

---

## Support

| Kanal | Link |
|-------|------|
| GitHub Issues | [Bug Reports](https://github.com/moag1000/HA-kkt-kolbe-integration/issues) |
| Fehlerbehebung | [TROUBLESHOOTING.md](TROUBLESHOOTING.md) |

---

## Lizenz

MIT License - siehe [LICENSE](./LICENSE)

---

<div align="center">

**Made with ❤️ and 🤖 by [@moag1000](https://github.com/moag1000) & [Claude Code](https://claude.ai/code)**

</div>

[releases-shield]: https://img.shields.io/github/v/release/moag1000/HA-kkt-kolbe-integration?style=for-the-badge
[releases]: https://github.com/moag1000/HA-kkt-kolbe-integration/releases
[validate-shield]: https://img.shields.io/github/actions/workflow/status/moag1000/HA-kkt-kolbe-integration/validate.yml?style=for-the-badge&label=Validate
[validate]: https://github.com/moag1000/HA-kkt-kolbe-integration/actions/workflows/validate.yml
[hacs]: https://github.com/hacs/integration
[hacsbadge]: https://img.shields.io/badge/HACS-Custom-orange.svg?style=for-the-badge
[license-shield]: https://img.shields.io/github/license/moag1000/HA-kkt-kolbe-integration.svg?style=for-the-badge
[license-url]: https://github.com/moag1000/HA-kkt-kolbe-integration/blob/main/LICENSE
[commits-shield]: https://img.shields.io/github/commit-activity/m/moag1000/HA-kkt-kolbe-integration?style=for-the-badge
[commits]: https://github.com/moag1000/HA-kkt-kolbe-integration/commits/main
[coffee-shield]: https://img.shields.io/badge/Buy%20Me%20A%20Coffee-FFDD00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black
[coffee]: https://buymeacoffee.com/moag1000
