---
name: kkt-add-device
description: Neues KKT-Kolbe-Gerät oder Modellvariante als Profil in device_types.py anlegen, mit Erkennung, Übersetzungen, Tests und DP-Doku. Nutzen bei Geräteanfragen (Issue-Vorlage new_device) oder neuen DP-Infos.
---

# Neues Gerät hinzufügen

Ziel: ein Profil in `KNOWN_DEVICES`, das richtig erkannt wird, übersetzte Entitäten hat und
nichts an bestehenden Geräten verschiebt.

## 1. Daten sammeln (nicht raten)

- Quellen in dieser Reihenfolge: Diagnose-Download des Nutzers (enthält seit 4.13.0 echte
  DP-Werte, Produkt-ID, Kategorie), „Query Things Data Model“ aus der Tuya IoT Platform,
  vorhandene Dateien in `known_configs/`, make-all/tuya-local (`kktkolbe_*.yaml` und Issues).
- Festhalten: Produkt-ID (`product_names`), Model (`model_id`), Geräte-ID-Präfix
  (`device_id_patterns`, die ersten 18 Zeichen), Kategorie, jeder DP mit Typ, Bereich, Enum-Werten.
- Prüfen, ob es eine bekannte Belegung ist: EASY9005SM/PLOOM = HERMES-Belegung (`easy_hood`),
  EASY HCM = eigene (`easy_hcm_hood`). Dann nur Produkt-ID/Muster ergänzen statt neues Profil.
- Hekr/WISEN-Geräte (ältere FREE, HERMES RGBW) sind kein Tuya und passen nicht in diese Integration.

## 2. Profil anlegen

- Neues Profil in `custom_components/kkt_kolbe/device_types.py` → `KNOWN_DEVICES`, Schlüssel
  `<modell>_<hood|cooktop|oven>`. Felder wie bei vorhandenen Profilen: `model_id`, `category`,
  `name`, `product_names`, `device_ids`, `device_id_patterns`, `platforms`, `data_points`, `entities`.
- Entitätsnamen sind englisch und stabil: Sie gehen in die Unique-ID ein
  (`{entry_id}_{platform}_dp{dp}[_zone{n}]_{name}`) und ergeben den `translation_key`.
  Namen bestehender Profile nie umbenennen.
- Ungeprüfte DPs mit `"advanced": True` (standardmäßig deaktiviert) und Kommentar „ungeprüft“.
- Licht mit Farbvorgaben: `effect_dp`, `effect_numeric`, `effect_offset`; RGB-Streifen, dessen
  DP zugleich an/aus ist: `mode_power`, `off_mode`, `default_mode`, ggf. `base_light_dp`.
- Kochfeld-Zonen in Bitfeld-DPs: `zone`, `zones_dp`, `num_zones`; Schreiben läuft über
  `bitfield_utils.py` und lehnt unbekannte/undekodierbare Werte ab. Sicherheit zuerst: keine
  Entität, die eine Zone unbeabsichtigt einschalten kann.
- Erkennung muss über `helpers/device_detection.py` greifen (Produkt-ID, Muster, Produktname,
  UDP-Produkt-Key). Keine Sonderlogik in den Flows.

## 3. Übersetzungen und Icons

- Für jede neue Entität Name in `strings.json`, `translations/en.json`, `translations/de.json`
  (gleiche Schlüssel). Modell-Label für die Modellauswahl ebenfalls.
- Zustandsabhängige Icons in `icons.json`, dann im Profil kein festes Icon für diesen Schlüssel nötig.

## 4. Tests und Doku

- `pytest tests/test_entity_naming.py tests/test_translations.py tests/test_device_detection.py`
  zuerst, dann die ganze Suite. Erkennung über Produkt-ID und Geräte-ID-Muster testen.
- DP-Tabelle in `known_configs/<MODELL>_datenpunkte.md` (Quelle angeben).
- README-Geräteliste und CHANGELOG `[Unreleased]` (Deutsch) ergänzen, klar schreiben „noch
  nicht an einem echten Gerät getestet“, wenn das so ist, und wo Rückmeldungen hinsollen (Issue).
