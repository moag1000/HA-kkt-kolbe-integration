# Apple Home (HomeKit) und Siri

KKT-Kolbe-Hauben lassen sich über die Home-Assistant-Integration **HomeKit Bridge** in Apple
Home bringen und dann per Siri steuern. Die Integration selbst spricht kein HomeKit; die Bridge
gibt ausgewählte Entitäten an Apple Home weiter.

## Einrichten

1. **Einstellungen → Geräte & Dienste → Integration hinzufügen → HomeKit Bridge**.
2. Im Modus „Bridge“ die Bereiche `fan`, `light` und `scene` freigeben (oder gezielt die
   Entitäten der Haube).
3. Den angezeigten Code in der Home-App scannen.

> Kochfeld-Entitäten **nicht** an HomeKit oder andere Sprachassistenten freigeben. Siehe
> [COOKTOP_SAFETY.md](COOKTOP_SAFETY.md).

## Was in Apple Home ankommt

| Entität | In Apple Home | Siri, Beispiel |
|---------|---------------|----------------|
| Lüfter (`fan.*`) | Ventilator mit Geschwindigkeit | „Stell den Dunstabzug auf 50 Prozent“ |
| Licht (`light.*`) | Lampe, ggf. mit Helligkeit | „Schalte das Licht am Dunstabzug ein“ |
| Szenen (`scene.*`) | Szene | „Aktiviere Dunstabzug RGB Rot“ |

Die Lüfterstufen werden auf Prozent verteilt:

| Prozent | HERMES & STYLE, HERMES, FLAT | EASY / PLOOM, ECCO HCM, SOLO HCM, EASY HCM |
|---------|------------------------------|--------------------------------------------|
| 0 % | aus | aus |
| 25 % | low | Stufe 2 |
| 50 % | middle | Stufe 4 bis 5 |
| 75 % | high | Stufe 6 bis 7 |
| 100 % | strong | Stufe 9 |

## Szenen für RGB-Farben (eingebaut)

HomeKit kennt keine Lichteffekte. Deshalb legt die Integration für jede Haube fertige Szenen an,
die als eigene Entitäten erscheinen. Eigene `scenes.yaml` sind dafür nicht nötig.

| Szene | Wirkung |
|-------|---------|
| Licht an | Haube ein, Lüfter bleibt aus, Licht ein |
| Licht aus | Licht aus |
| Haube aus | Haube aus |
| RGB Aus, RGB Weiss, RGB Rot, RGB Gruen, RGB Blau, RGB Gelb, RGB Lila, RGB Orange, RGB Cyan, RGB Gruen hell | Farbvorgaben (HERMES & STYLE, HERMES, EASY / PLOOM) |
| RGB Weiss, RGB Farbe, RGB Szene, RGB Musik | Lichtmodi (ECCO HCM, SOLO HCM, EASY HCM) |

Die Szenennamen sind ohne Umlaute, damit Siri sie zuverlässig erkennt. Der Gerätename steht
davor, also z. B. „Dunstabzug RGB Rot“. In der Home-App kann man Szenen umbenennen und einem
Raum zuordnen.

> **EASY9005SM:** „RGB Aus“ schaltet das RGB-Licht derzeit nicht aus, die Farben funktionieren
> ([#45](https://github.com/moag1000/HA-kkt-kolbe-integration/issues/45)).

RGB, Helligkeit und Szenen gehen nur über die **lokale** Verbindung, die Tuya-Cloud bietet diese
Datenpunkte nicht an. Ohne lokale IP meldet die Integration das unter **Einstellungen →
Reparaturen**.

## In Home Assistant: Lichteffekte

Innerhalb von Home Assistant geht es auch ohne Szenen: Das RGB-Licht (bzw. bei HCM-Hauben das
Licht) hat Effekte, die im Attribut `effect_list` stehen.

```yaml
action: light.turn_on
target:
  entity_id: light.dunstabzug_rgb_licht
data:
  effect: "Rot"
```

## Fehlerbehebung

- **Szenen fehlen in Apple Home:** In den Optionen der HomeKit Bridge prüfen, ob `scene`
  freigegeben ist. Nach Änderungen die Bridge neu laden.
- **Siri versteht den Namen nicht:** Szene in der Home-App kürzer oder eindeutiger benennen.
- **Farbe ändert sich nicht:** Szene in Home Assistant direkt ausführen. Passiert dort auch
  nichts, ist das Gerät vermutlich nur über die Cloud verbunden (Entität „Verbindungsmodus“
  prüfen) oder nicht erreichbar.
