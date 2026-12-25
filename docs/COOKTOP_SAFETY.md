# Kochfeld sicher steuern

Ein Kochfeld ist kein Lichtschalter. Ein falscher Befehl, ein Missverständnis eines
Sprachassistenten oder eine Automation mit Denkfehler kann eine heiße Zone hinterlassen. Diese
Seite sagt, was die Integration absichert und was du selbst beachten solltest.

## Kurz

- **Automationen dürfen ausschalten, warnen und überwachen. Einschalten nur von Hand.**
- Kochfeld-Entitäten **nicht** für Assist, KI-Agents, Alexa, Google oder HomeKit freigeben
  (**Einstellungen → Sprachassistenten → Entitäten freigeben**).
- Die Kindersicherung am Gerät gibt es auch als Schalter in Home Assistant. Lass sie an, wenn
  Kinder im Haus sind.
- Im Zweifel: Gerät am Gerät selbst oder an der Sicherung ausschalten.

## Was die Integration absichert

- **Zonenwerte werden geprüft.** Alle Zonen stehen in einem gemeinsamen Datenpunkt. Die
  Integration schreibt eine Zone nur, wenn das Gerät den aktuellen Wert gemeldet hat und er sich
  lesen lässt. Sonst lehnt sie den Befehl ab, statt auf ein leeres Feld zu schreiben und dabei
  andere Zonen zu verändern. Stufe und Zonennummer werden auf den erlaubten Bereich geprüft.
- **Ausfall wird sichtbar.** Ist das Kochfeld nicht erreichbar, werden seine Entitäten
  „nicht verfügbar“, statt eine alte, vielleicht eingeschaltete Zone als aktuell zu zeigen.
- **Notaus.** `kkt_kolbe.emergency_stop` (mit `confirm: true`) schaltet alle KKT-Kolbe-Geräte über
  ihren Hauptschalter aus, `kkt_kolbe.bulk_power_off` gezielt nur die Kochfelder.
- **Ereignisse.** Die Entität „Geräte-Ereignisse“ meldet `zone_error`, wenn eine Zone einen
  Fehler hat.

## Bestätigung am Gerät

Viele Tuya-Kochfelder führen Fernbefehle, die eine Zone einschalten oder hochstellen, erst aus,
wenn jemand am Gerät bestätigt (Piepton, Anzeige im Display). Das ist eine Schutzfunktion der
Firmware, kein Fehler der Integration, und lässt sich nicht umgehen. Ob und wie das beim
IND7705HC mit deiner Firmware so ist, steht in der Bedienungsanleitung; Rückmeldungen dazu gern
als [Issue](https://github.com/moag1000/HA-kkt-kolbe-integration/issues).

Passiert nach einem Befehl „nichts“:

1. Aufs Display schauen: Wartet das Kochfeld auf eine Bestätigung?
2. Ist die Kindersicherung an? Dann nimmt das Kochfeld möglicherweise keine Befehle an.
3. Ist die Entität verfügbar? Siehe [TROUBLESHOOTING.md](../TROUBLESHOOTING.md).
4. Debug-Protokoll einschalten (**Einstellungen → Geräte & Dienste → KKT Kolbe → ⋮ →
   Debug-Protokollierung aktivieren**) und den Befehl wiederholen.

## Gute und schlechte Automationen

Gut, weil sie nur ausschaltet:

```yaml
alias: "Kochfeld aus, wenn niemand zu Hause ist"
triggers:
  - trigger: numeric_state
    entity_id: zone.home
    below: 1
    for:
      minutes: 5
actions:
  - action: kkt_kolbe.bulk_power_off
    data:
      device_types:
        - cooktop
      confirm: true
```

Schlecht, weil sie ohne Aufsicht einschaltet:

```yaml
# NICHT so: schaltet eine Zone ein, sobald jemand nach Hause kommt
alias: "Auto-Kochen"
triggers:
  - trigger: state
    entity_id: person.jemand
    to: "home"
actions:
  - action: number.set_value
    target:
      entity_id: number.kochfeld_zone_1_leistungsstufe
    data:
      value: 5
```

Weitere Beispiele zum Überwachen: [AUTOMATION_EXAMPLES.md](AUTOMATION_EXAMPLES.md#kochfeld).
