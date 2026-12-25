# Einrichtung über die SmartLife- oder Tuya-Smart-App

Der einfachste Weg: Du meldest Home Assistant mit einem QR-Code an deinem SmartLife- oder
Tuya-Smart-Konto an. Die Integration holt sich Geräte und Local Keys selbst.

**Kein Tuya-Entwicklerkonto nötig.**

## Voraussetzungen

- Das KKT-Kolbe-Gerät ist in der **SmartLife**- oder **Tuya-Smart**-App eingerichtet und
  funktioniert dort.
- Home Assistant **2026.9.0** oder neuer, Integration über HACS installiert
  (siehe [README](../README.md#installation)).

## Schritt für Schritt

1. **Benutzercode in der App suchen:** **Ich** → Einstellungen (Zahnrad oben) → **Konto und
   Sicherheit** → ganz unten **Benutzercode** (englisch „User Code“).
2. In Home Assistant: **Einstellungen → Geräte & Dienste → Integration hinzufügen → KKT Kolbe**.
3. **SmartLife / Tuya Smart App (empfohlen)** wählen und den Benutzercode eingeben. Welche der
   beiden Apps du nutzt, erkennt die Integration selbst.
4. **QR-Code scannen:** In der App auf **Ich**, dann oben auf das **Scan**-Symbol, den Code
   scannen und die Anmeldung in der App bestätigen. Danach in Home Assistant **Absenden**. Der
   Code gilt 2 Minuten.
5. **Gerät wählen:** Angeboten werden nur KKT-Kolbe-Geräte, die noch nicht hinzugefügt sind.
6. Die Integration sucht das Gerät im lokalen Netz. Findet sie es, steuert sie es lokal, sonst
   über die SmartLife-Cloud.

Ist das Modell noch unbekannt (neue Produkt-ID), fragt die Integration nach dem ähnlichsten
Modell. Bitte melde die Produkt-ID dann in einem
[Issue](https://github.com/moag1000/HA-kkt-kolbe-integration/issues/new?template=new_device.yml),
damit es künftig erkannt wird.

## Ein Konto, mehrere Geräte

Das Konto ist **ein** Eintrag, jedes Gerät ein Untereintrag darunter.

- **Weiteres Gerät:** Am Konto-Eintrag auf **Gerät hinzufügen**. Kein neuer QR-Code nötig.
  Alternativ beim Hinzufügen der Integration **Gerät des angemeldeten Kontos hinzufügen** wählen.
- **Gerät ändern:** Am Gerät **⋮ → Neu konfigurieren**: IP-Adresse und Local Key, Modell oder
  Optionen („Erweiterte Entitäten“, „Lüfter beim Einschalten aus lassen“).
- **Gerät entfernen:** Am Gerät **⋮ → Löschen**. Das Konto bleibt.

## Lokal oder Cloud

- Mit lokaler IP steuert die Integration das Gerät direkt im Heimnetz (Tuya-Protokoll 3.3 bis
  3.5). Änderungen am Gerät kommen per Push in rund einer Sekunde an.
- Ohne lokale Verbindung läuft alles über die SmartLife-Cloud. Das braucht Internet und ist
  etwas langsamer.
- **RGB, Helligkeit und Szenen** der Hauben gehen nur lokal. Fehlt die IP, erscheint unter
  **Einstellungen → Reparaturen** ein Hinweis mit der Lösung.
- Welcher Weg gerade genutzt wird, zeigt die Entität **Verbindungsmodus**.

Wird das Gerät in der App neu gekoppelt, ändert sich sein Local Key. Die Integration holt den
neuen Key dann selbst aus dem Konto.

## Häufige Fragen

### Mein Gerät erscheint nicht in der Liste

- Ist es in der App sichtbar und online?
- Ist es schon hinzugefügt? Dann steht es unter dem Konto-Eintrag.
- Nur KKT-Kolbe-Geräte werden angeboten. Ein Gerät, das in der App anders heißt oder nicht als
  KKT Kolbe erkannt wird, bitte mit Produkt-ID als Issue melden.

### Der QR-Code ist abgelaufen

Nach 2 Minuten bietet die Integration **Erneut versuchen** an, das erzeugt einen neuen Code.

### Benutzercode nicht gefunden

App aktualisieren. Der Pfad kann je nach App-Version leicht anders heißen („Konto und
Sicherheit“ bzw. „Account and Security“).

### „Erneut anmelden“ wird verlangt

Läuft die Anmeldung ab, meldet Home Assistant eine Neuanmeldung für das Konto. Darauf klicken,
neuen QR-Code scannen, fertig. Geräte, Entitäten und Automationen bleiben erhalten.

## Vergleich der Einrichtungswege

| | SmartLife / Tuya Smart | Tuya IoT Platform | Manuell |
|-|------------------------|-------------------|---------|
| Entwicklerkonto | nicht nötig | nötig, API-Abo muss verlängert werden | nicht nötig |
| Local Key | automatisch | automatisch | selbst eintragen |
| Neuer Key nach Neukopplung | automatisch | über Reparaturen | selbst eintragen |
| Cloud-Fallback | ja | ja | nein |
| Online-Status aus der Cloud | ja | nein (alte Werte möglich) | – |

Manuell eignet sich, wenn du IP, Geräte-ID und Local Key schon kennst (z. B. aus tinytuya, siehe
[Anleitung](../known_configs/tinytuya_cloud_api_guide.md)) und ganz ohne Cloud arbeiten willst.

## Bei Problemen

[TROUBLESHOOTING.md](../TROUBLESHOOTING.md) lesen, sonst ein
[Issue](https://github.com/moag1000/HA-kkt-kolbe-integration/issues/new?template=bug_report.yml)
mit Diagnose-Download des Geräts erstellen.
