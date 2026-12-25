# Sicherheitsrichtlinie

## Unterstützte Versionen

Sicherheitskorrekturen gibt es für die jeweils neueste Version (derzeit 4.13.x). Ältere
Versionen bitte aktualisieren.

| Version | Unterstützt |
|---------|-------------|
| 4.13.x | ✅ |
| < 4.13 | ❌ |

## Sicherheitslücke melden

**Bitte keine Sicherheitsprobleme in öffentlichen Issues melden.**

Erstelle stattdessen ein [Issue](https://github.com/moag1000/HA-kkt-kolbe-integration/issues/new?template=bug_report.yml)
**ohne Details**, nur mit dem Hinweis „Sicherheitsproblem, bitte Kontakt“. [@moag1000](https://github.com/moag1000)
meldet sich dann und vereinbart einen privaten Weg für die Einzelheiten.

Hilfreich sind: Beschreibung, Schritte zur Reproduktion, mögliche Auswirkungen und, falls
vorhanden, ein Lösungsvorschlag. Eine erste Antwort gibt es in der Regel innerhalb von 48 Stunden.
Nach der Behebung steht der Fix im CHANGELOG, auf Wunsch mit Nennung der meldenden Person.

## Kochfelder

Diese Integration kann Kochfelder steuern. Die Software ist großteils mit KI-Unterstützung
entstanden und durch automatische Tests abgesichert, aber nicht jedes Geräteprofil wurde an
echter Hardware geprüft. Nutzung auf eigene Verantwortung.

- Kochzonen nicht automatisch oder per Sprachassistent einschalten lassen.
- Kindersicherung nutzen, wenn Kinder im Haus sind.
- Details: [docs/COOKTOP_SAFETY.md](docs/COOKTOP_SAFETY.md).

## Zugangsdaten

- Die Integration wird nur über die Oberfläche eingerichtet. Local Key, Tokens und API-Zugang
  speichert Home Assistant im Config Entry unter `.storage/core.config_entries`, **unverschlüsselt**
  wie bei allen Integrationen. Backups von Home Assistant enthalten diese Daten; schütze sie
  entsprechend.
- Die Integration schreibt Local Key und Tokens nicht ins Protokoll, auch nicht im
  Debug-Modus. Der Diagnose-Download entfernt Local Key, Tokens, Zugangsdaten und IP-Adressen.
- Vor dem Teilen von Protokollen, Diagnose-Dateien oder API-Antworten in Issues trotzdem
  prüfen: Local Key, volle Geräte-ID, öffentliche IP-Adresse und Standort (`lat`/`lon` in
  Tuya-API-Antworten) gehören nicht hinein.
- Wurde ein Local Key öffentlich, das Gerät in der App neu koppeln. Danach gilt ein neuer Key.

## Netzwerk

- Lokal spricht die Integration das verschlüsselte Tuya-Protokoll (3.3 bis 3.5) im Heimnetz.
- Mit SmartLife-Konto oder Tuya IoT Platform läuft zusätzlich eine Verbindung zur Tuya-Cloud,
  als Fallback und für Token und Local Key. Manuell eingerichtete Geräte arbeiten ohne Cloud.
- Die Action `kkt_kolbe.update_local_key` dürfen nur Administratoren ausführen.
