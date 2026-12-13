---
name: ha-integration-audit
description: Home-Assistant-Integration auf bekannte Fehlermuster prüfen (Zustand, Verfügbarkeit, Actions, Flows, Migrationen, Logging von Secrets, Tests). Nutzen für Code-Reviews, Audits und vor größeren Releases.
---

# Audit auf bekannte Fehlermuster

Jeder Punkt unten ist in dieser Integration schon einmal als echter Fehler aufgetreten.
Fund → Test, der ihn zeigt → Fix → CHANGELOG aus Nutzersicht. Eine PR pro Thema.

## Zustand und Verfügbarkeit
- [ ] Liefert ein Abruf nach Fehler alte Daten als Erfolg zurück? Muss `UpdateFailed` werfen,
      sonst wird ein Gerät nie „nicht verfügbar“ und eingefrorene Werte lösen Automationen aus.
- [ ] Zählen alle Verbindungswege (lokal, SmartLife, IoT) ihre Fehlschläge für die Verfügbarkeit?
- [ ] Optimistische Werte pro Entität statt pro Gerät/DP? Alle Entitäten müssen denselben
      Overlay lesen (`pending_writes.effective_dps`), Bestätigung auch bei anderer Schreibweise
      (`"true"`/`True`, `"3"`/`3`).
- [ ] Fällt eine Entität auf einen fremden DP zurück, wenn ihr eigener fehlt?
- [ ] Unbekannte Werte als 0/aus anzeigen statt `None` (unbekannt)?
- [ ] Bitfeld-DPs (mehrere Zonen in einem DP): Schreiben auf ungemeldeten oder nicht dekodierbaren
      Wert setzt andere Zonen auf 0. Bereichsprüfung (> 255 bricht um, Zone 0 = letzte Zone).

## Actions
- [ ] Jede Action hat ein Schema; Ziele über `target` (Gerät/Entität/Bereich); alte Parameter
      (`device_id`, `entry_id`) funktionieren weiter.
- [ ] Entitäten über Unique-ID aus dem Profil finden, nie per Textsuche in `entity_id`
      (deutsche entity_ids!).
- [ ] Fehler werden gesammelt und gemeldet, nicht verschluckt; übersetzte `HomeAssistantError`.
- [ ] Ohne Ziel nicht still auf alle Geräte wirken (z. B. Local Key).
- [ ] Registrierung in `async_setup`, nicht pro Eintrag.

## Interne Aufrufer und Schnittstellen
- [ ] `hasattr`/`getattr(..., None)` auf Coordinator/Gerät verdeckt Tippfehler und fehlende
      Methoden (Hybrid-Coordinator hatte kein `.device`). Direkt zugreifen, mypy strict prüft.
- [ ] Wird ein Feld an einer Stelle geschrieben und an einer anderen gelesen (`local_key` vs.
      `access_token`, Tokens am Gerät statt am Konto)? Ein Helper für beides.
- [ ] Ausnahmen-Konstruktoren nur mit Keyword-Parametern; jeder Übersetzungsschlüssel mit
      allen Platzhaltern vorhanden.
- [ ] Breite `except Exception` nur an echten I/O-/Isolationsgrenzen.

## Flows, Einträge, Migration
- [ ] Kein Config-Entry-Update-Listener zusammen mit `async_update_reload_and_abort`
      (ab HA 2026.12 ein Fehler). `OptionsFlowWithReload` nutzen.
- [ ] Reauth/Reconfigure schreiben an den Eintrag, den das Setup liest (Konto vs. Gerät/Subentry),
      und überschreiben die LAN-IP nicht mit der WAN-IP aus der Cloud.
- [ ] Leere Secret-Felder behalten den gespeicherten Wert, wenn das Formular das verspricht.
- [ ] Migrationen: idempotent, fortsetzbar, Unique-IDs/Entity-IDs/Namen/Bereiche/Deaktivierungen
      bleiben. Entitäten **vor** dem Gerät umziehen, sonst löscht die Registry sie. Downgrade-Schutz.
- [ ] Tote Optionen (nie gelesen) und tote Repair-Flows/Issue-Texte entfernen.
- [ ] Jede Flow-Ausgabe übersetzt (autouse-Fixture `check_flow_translations`).

## Lifecycle und Discovery
- [ ] Hintergrund-Tasks (Discovery, Tracker) überleben den Reload des letzten Eintrags und stoppen
      bei `EVENT_HOMEASSISTANT_STOP` bzw. beim Löschen des letzten Eintrags.
- [ ] Sockets bei Fehler/Timeout/Unload schließen; Zugriffe auf einen Socket serialisieren.
- [ ] Kein eigener mDNS-Browser neben HAs Zeroconf (doppelte Flows, fremde Geräte abgefragt).
- [ ] Langsame Downloads (Icons) nicht im Setup abwarten.

## Sicherheit und Datenschutz
- [ ] Keine Secrets im Log, auch nicht als Hex/Zeichencodes/teilweise.
- [ ] Diagnose: `async_redact_data` für Local Key, Secrets, Tokens, IPs in allen Abschnitten.
- [ ] Keine Daten an Drittdienste (z. B. QR-Code-Erzeugung lokal mit `QrCodeSelector`).

## Tests und Quality Scale
- [ ] `quality_scale.yaml` beschreibt den echten Stand (Coverage ehrlich messen).
- [ ] Tests richten echte Einträge ein und rufen `hass.services.async_call` mit `target` auf,
      statt nur Mocks aufzurufen.
- [ ] Flaky Tests: auf Hintergrund-Reloads warten (`await hass.async_block_till_done()`).
