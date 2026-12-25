# Bekannte Gerätedaten

Referenzdaten zu den unterstützten Geräten. Maßgeblich für die Integration ist das Profil in
`custom_components/kkt_kolbe/device_types.py` (`KNOWN_DEVICES`); diese Dateien sind die Quellen
dafür.

## Dateien

| Datei | Inhalt |
|-------|--------|
| `*_datenpunkte.md` | Datenpunkte (DPs) pro Modell, mit Quelle und Abgleich |
| `*_things_data_model.json` | „Query Things Data Model“ aus der Tuya IoT Platform |
| `*_properties.json`, `*_property_codes.txt` | Eigenschaften und Codes aus der Tuya-API |
| `*_api_curl_request_example*.txt` | Beispielanfragen an die Tuya-API (anonymisiert) |
| `*_category_info.json` | Tuya-Kategorien `yyj` (Haube), `dcl` (Kochfeld), `xfj` |
| `datenmodell_aussagen.md` | Was das Tuya-Datenmodell aussagt und was nicht |
| `tinytuya_cloud_api_guide.md` | Local Key und Geräte-ID mit tinytuya auslesen |

## Geräte

| Modell | Profil | Lüfter | Besonderheiten | Stand |
|--------|--------|--------|----------------|-------|
| HERMES & STYLE | `hermes_style_hood` | 4 Stufen | RGB (DP 101), Helligkeit | am echten Gerät getestet |
| HERMES | `hermes_hood` | 4 Stufen | RGB, Helligkeit | Belegung wie HERMES & STYLE |
| FLAT | `flat_hood` | 4 Stufen | ohne RGB | aus Tuya-Daten |
| EASY9005SM, PLOOM6005 | `easy_hood` | 9 Stufen | HERMES-Belegung, RGB auf DP 102 | Community (Issue #5, #8) |
| ECCO HCM | `ecco_hcm_hood` | 9 Stufen | RGBW, Kohle- und Metallfilter | aus Tuya-Daten |
| SOLO HCM | `solo_hcm_hood` | 9 Stufen | wie ECCO HCM | aus Tuya-Daten, Abgleich mit tuya-local in `SOLO_HCM_datenpunkte.md` |
| EASY909SHCM, EASY609SHCM | `easy_hcm_hood` | 9 Stufen | HCM-Belegung | ungetestet (DPs aus tuya-local #5332) |
| IND7705HC | `ind7705hc_cooktop` | – | 5 Zonen in Bitfeld-DPs | siehe `IND7705HC_datenpunkte.md` |
| EB8313HC | `eb8313hc_oven` | – | Programme, Temperatur, Timer, Tür | DPs aus echtem Gerät (Issue #6), Integration ungetestet |

Gesucht werden Tester für die Backöfen **EB8317HC** (vermutlich wie EB8313HC) und **EB8313ED**
(mit Kerntemperaturfühler, DPs unbekannt).

Wie ein neues Profil entsteht: [docs/DEVELOPER_GUIDE.md](../docs/DEVELOPER_GUIDE.md).
