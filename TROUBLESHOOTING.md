# Fehlerbehebung

## Zuerst nachsehen

Auf der Geräteseite (**Einstellungen → Geräte & Dienste → KKT Kolbe → Gerät**) stehen unter
„Diagnose“:

| Entität | Bedeutung |
|---------|-----------|
| **Gerät verbunden** | Lokale Verbindung oder Cloud liefert gerade Daten |
| **Cloud-API verbunden** | Verbindung zur SmartLife-Cloud bzw. Tuya IoT Platform steht |
| **Verbindungsmodus** | Ob gerade lokal oder über die Cloud gesteuert wird |
| **Neu verbinden** (Button) | Baut die lokale Verbindung sofort neu auf |

Außerdem lohnt ein Blick unter **Einstellungen → Reparaturen**: Die Integration meldet dort
fehlende IP-Adressen, abgelaufene Local Keys, eine geänderte Geräte-ID und Konflikte mit
LocalTuya, jeweils mit einer Lösung zum Anklicken.

---

## Gerät ist „nicht verfügbar“

Seit 4.13.3 ist das so gewollt, solange ein Gerät nicht erreichbar ist: Vorher blieben die
letzten Werte stehen. Kurze Aussetzer überbrückt die Integration. Mit SmartLife-Konto werden die
Entitäten nach rund 90 Sekunden ohne Antwort „nicht verfügbar“, bei rein lokaler Verbindung
später, weil die Abstände zwischen den Versuchen wachsen. Antwortet das Gerät wieder, kommen die
Entitäten von selbst zurück; schneller mit **Neu verbinden**.

Den Grund nennt das Protokoll einmal pro Ausfall (**Einstellungen → System → Protokolle**, nach
`kkt_kolbe` suchen):

| Meldung | Bedeutung |
|---------|-----------|
| `device is offline (Tuya cloud)` | Auch die SmartLife-Cloud sieht das Gerät nicht: kein WLAN oder kein Strom |
| `Device not reachable on port 6668` | Keine lokale Verbindung: falsche IP, anderes Netz oder Gerät aus |
| `Authentication failed` / `Local auth failed` | Local Key falsch oder veraltet |
| `Circuit breaker tripped` | Viele Fehlschläge hintereinander, längere Pause vor dem nächsten Versuch |
| `Connected to device at …` | Lokale Verbindung steht |
| `Fetching … data recovered` | Das Gerät ist zurück |

Stehen `device is offline (Tuya cloud)` und `Device not reachable on port 6668` zusammen im
Protokoll, hat das Gerät kein WLAN oder keinen Strom. Dann in der App nachsehen, ob es dort
online ist, und das Gerät notfalls kurz stromlos machen.

> **Tuya IoT Platform:** Über ein eigenes Entwicklerkonto meldet die Cloud nicht, ob ein Gerät
> online ist. Dort können bei einem Ausfall alte Werte stehen bleiben.

---

## Keine lokale Verbindung

Lokal spricht die Integration per TCP auf Port **6668** mit dem Gerät.

1. **IP prüfen:** Im Router (Liste der WLAN-Geräte) die IP des Geräts nachsehen und am besten
   fest vergeben. Hat sie sich geändert: am Gerät **⋮ → Neu konfigurieren → Adresse und Local
   Key**.
2. **Netz prüfen:** Home Assistant und Gerät müssen sich erreichen können. Getrennte VLANs,
   Gäste-WLAN oder „Client-Isolation“ verhindern das. Test von einem Rechner im selben Netz:
   `nc -vz <IP> 6668`.
3. **Nur eine lokale Verbindung:** Viele Tuya-Geräte nehmen nur eine lokale Verbindung gleichzeitig
   an. Läuft das Gerät zusätzlich in LocalTuya, Tuya Local oder einem tinytuya-Skript, dort
   entfernen.
4. **Docker:** Home Assistant im Container braucht `network_mode: host`, sonst klappt auch die
   Netzwerksuche nicht.

Mit SmartLife-Konto läuft das Gerät ohne lokale Verbindung über die Cloud weiter, nur RGB,
Helligkeit und Szenen der Hauben fehlen dann.

---

## Local Key falsch oder geändert

Der Local Key ändert sich, wenn das Gerät in der App neu gekoppelt wird. Er hat 16 Zeichen.

- **SmartLife-Konto:** Die Integration holt den neuen Key selbst aus dem Konto. Klappt das
  nicht, am Konto neu anmelden (siehe unten).
- **Tuya IoT Platform:** Unter **Reparaturen** erscheint „Local Key abgelaufen“; die Reparatur
  holt den neuen Key aus der Cloud.
- **Manuell eingerichtet:** Neuen Key z. B. mit `python -m tinytuya wizard` auslesen
  ([Anleitung](known_configs/tinytuya_cloud_api_guide.md)) und am Gerät unter **Neu
  konfigurieren → Adresse und Local Key** eintragen. Oder die Action `kkt_kolbe.update_local_key`
  nutzen (nur Administratoren).

---

## Gerät wird nicht gefunden

Die Netzwerksuche hört auf die UDP-Ports **6666**, **6667** und **7000** und nutzt die
Zeroconf-Erkennung von Home Assistant.

- **LocalTuya** oder andere Tuya-Integrationen belegen diese Ports. Die Integration meldet das
  unter **Reparaturen**.
- Die Suche funktioniert nur im selben Netz (Broadcasts gehen nicht über VLAN-Grenzen).
- Abhilfe ist immer: IP von Hand eingeben. Beim SmartLife-Setup reicht es, das Gerät ohne IP
  hinzuzufügen und die IP später unter **Neu konfigurieren** einzutragen.

---

## SmartLife-Anmeldung

**Benutzercode wird nicht angenommen:** In der App unter **Ich → Einstellungen → Konto und
Sicherheit → Benutzercode** nachsehen und ohne Leerzeichen kopieren. Der Code muss aus dem Konto
stammen, in dem das Gerät eingerichtet ist.

**QR-Code abgelaufen:** Er gilt 2 Minuten. Danach **Erneut versuchen** wählen, das erzeugt einen
neuen Code. Gescannt wird in der App unter **Ich → Scan-Symbol oben**, nicht mit der Kamera-App.

**Keine KKT-Geräte gefunden:** Das Gerät muss in genau diesem Konto eingerichtet sein. Bereits
hinzugefügte Geräte werden ausgeblendet, sie stehen unter dem Konto-Eintrag.

**„Erneut anmelden“:** Läuft die Anmeldung ab, verlangt Home Assistant eine Neuanmeldung am
Konto. Darauf klicken und einen neuen QR-Code scannen. Geräte und Automationen bleiben erhalten;
die Integration nicht löschen.

**Tuya-Fehler 2008 („command not supported“):** Nach einem Firmware-Update kennt der
Gerätecache der Cloud neue Befehle noch nicht. Die Action `kkt_kolbe.refresh_smartlife_cache`
lädt ihn neu. RGB, Helligkeit und Szenen gehen über die Cloud grundsätzlich nicht, dafür braucht
es die lokale IP.

---

## Tuya IoT Platform

| Fehlercode | Bedeutung | Was tun |
|------------|-----------|---------|
| 1010, 1011, 1012 | Token abgelaufen oder ungültig | Erneuert die Integration selbst |
| 1004 | Signatur falsch | Access ID und Access Secret prüfen |
| 1110, 1113, 1199 | Zu viele Anfragen | Wartet die Integration ab |
| 28841004, 28841104 | Kontingent aufgebraucht | Integration pausiert eine Stunde; API-Abo im Projekt verlängern |

Außerdem prüfen:

- Ist das Abo „IoT Core“ im Cloud-Projekt noch aktiv? Die kostenlose Testphase läuft ab und muss
  verlängert werden.
- Passt das Rechenzentrum (EU, US, CN, IN) zum Konto der App?
- Ist die App unter **Devices → Link App Account** mit dem Projekt verknüpft?

Wer kein Entwicklerkonto braucht: Das SmartLife-Setup ist einfacher und hat keine Abo-Grenzen.

---

## Lüfter und Licht

**Lüfter startet beim Einschalten der Haube oder des Lichts mit:** Das macht die Firmware vieler
Hauben. In den Optionen des Geräts **Lüfter beim Einschalten aus lassen** aktivieren; die
Integration schaltet den Lüfter dann gleich wieder aus.

**Lüfterstufe ändert sich nicht:** Die Haube muss an sein; der Lüfter schaltet sie bei Bedarf
mit ein. Kommt der Befehl an, aber das Gerät meldet einen anderen Wert zurück, zeigt Home
Assistant nach etwa 8 Sekunden wieder den Gerätewert.

**RGB-Licht reagiert nicht:** RGB geht nur lokal (siehe oben). Bei HERMES & STYLE reagiert der
Streifen nur, wenn das weiße Licht an ist; das RGB-Licht schaltet es deshalb mit ein. EASY9005SM:
„RGB aus“ funktioniert derzeit nicht ([#45](https://github.com/moag1000/HA-kkt-kolbe-integration/issues/45)).

**Entitäten fehlen (z. B. Lüfterstufe als Auswahl, RGB-Modus, Filterstatus):** In den Optionen
des Geräts **Erweiterte Entitäten** einschalten. Einige ungeprüfte Datenpunkte sind
standardmäßig deaktiviert und lassen sich auf der Geräteseite unter „Entitäten“ aktivieren.

**Falsches Modell erkannt:** Am Gerät **Neu konfigurieren → Modell** wählen. Bitte als Issue
melden, damit die Erkennung korrigiert wird.

---

## Kochfeld

Ein Kochfeld führt manche Befehle erst nach Bestätigung am Gerät aus, und Zonen werden nur
geschrieben, wenn das Gerät ihren aktuellen Wert gemeldet hat. Details in
[docs/COOKTOP_SAFETY.md](docs/COOKTOP_SAFETY.md).

Viele Firmwares lassen die Zonen-Datenpunkte (161 bis 167) aus der normalen Statusantwort weg.
Die Integration fragt sie dann gesondert an, höchstens einmal pro Minute. Bis dahin stehen
Zonenwerte auf „Unbekannt“.

---

## Debug-Protokoll und Diagnose

**Debug-Protokoll:** **Einstellungen → Geräte & Dienste → KKT Kolbe → ⋮ → Debug-Protokollierung
aktivieren**, Problem nachstellen, wieder deaktivieren. Home Assistant lädt das Protokoll dann
herunter. Dauerhaft über `configuration.yaml`:

```yaml
logger:
  logs:
    custom_components.kkt_kolbe: debug
```

**Diagnose:** Auf der Geräteseite **⋮ → Diagnose herunterladen**. Die Datei enthält
Datenpunkt-Werte, Produkt-ID und Kategorie. Local Key, Tokens, Zugangsdaten und IP-Adressen
werden vorher entfernt.

## Hilfe holen

[Issue erstellen](https://github.com/moag1000/HA-kkt-kolbe-integration/issues/new?template=bug_report.yml)
mit Home-Assistant-Version, Integrationsversion, Modell, Einrichtungsweg, Diagnose-Datei und den
Protokollzeilen.

## Neu einrichten (letzter Ausweg)

Erst **Neu konfigurieren** und **Neu verbinden** versuchen. Wer das Gerät trotzdem löscht und
neu hinzufügt, verliert eigene Namen, Bereiche und deaktivierte Entitäten; Entitäts-IDs können
sich ändern, dann Automationen und Dashboards prüfen.

## Weitere Dokumentation

- [README](README.md)
- [SmartLife-Einrichtung](docs/SMARTLIFE_SETUP.md)
- [Automationen](docs/AUTOMATION_EXAMPLES.md)
- [Kochfeld-Sicherheit](docs/COOKTOP_SAFETY.md)
