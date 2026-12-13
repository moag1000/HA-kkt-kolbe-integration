# KKT Kolbe Integration - Quality Scale

Maßgeblich ist [`custom_components/kkt_kolbe/quality_scale.yaml`](custom_components/kkt_kolbe/quality_scale.yaml):
Dort steht für jede Regel der
[Integration Quality Scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/)
der Status mit Begründung. Diese Datei fasst nur zusammen und wird beim Ändern der YAML mitgezogen.

## Stand (Dezember 2026, Version 4.13.0)

- 47 Regeln erfüllt, 1 ausgenommen (`entity-event-setup`), 2 offen.
- **Offen: `test-coverage` (Silver)**. Die Regel verlangt über 95 % Zeilenabdeckung. Gemessen
  waren am 13.12.2026 76 % (`pytest --cov`, 625 Tests), die schwächsten Module stehen in der YAML. Formell
  ist Silver damit nicht erreicht, auch wenn alle übrigen Silver- und Gold-Regeln erfüllt sind.
  Frühere Fassungen dieser Datei nannten „Gold 100 %“ und „Coverage > 95 %“; das war nie gemessen.
- **Offen: `async-dependency` (Platinum)**. tinytuya ist synchron, jeder Gerätezugriff läuft
  über `hass.async_add_executor_job`. Ohne native Async-Bibliothek nicht erfüllbar.

## Pflege

- Eine Regel nur auf `done` setzen, wenn es nachprüfbar stimmt (Coverage messen, nicht schätzen).
- Beim Audit hilft `.claude/skills/ha-integration-audit/SKILL.md`; dort steht auch
  „Quality-Scale-Drift“ als bekanntes Fehlermuster.
