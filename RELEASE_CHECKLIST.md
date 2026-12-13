# Release Checklist

Ausführliche Anleitung für Claude-Sessions: [`.claude/skills/kkt-release/SKILL.md`](.claude/skills/kkt-release/SKILL.md).

## Vor dem Release

### 1. Versionsnummer in allen vier Dateien
- [ ] `custom_components/kkt_kolbe/manifest.json` (`version`)
- [ ] `custom_components/kkt_kolbe/const.py` (`VERSION`)
- [ ] `pyproject.toml` (`version`)
- [ ] `info.md` (Versions-Badge)

### 2. CHANGELOG
- [ ] `## [Unreleased]` → `## [X.Y.Z] - JJJJ-MM-TT`, neues leeres `## [Unreleased]` darüber
- [ ] Warnhinweise oben und fett (Migration ohne Downgrade → Backup, Sicherheitshinweise, neue Mindestversion HA)
- [ ] Ungetestete Geräteprofile als solche gekennzeichnet

### 3. Validierung
- [ ] Release-PR mit grüner CI (ruff, mypy strict, Tests, HACS, hassfest) gemergt

## Veröffentlichen

Der Tag wird beim Veröffentlichen in der GitHub-Oberfläche angelegt (Cloud-Sessions können
keine Tags pushen und keine Releases anlegen):

1. `https://github.com/moag1000/HA-kkt-kolbe-integration/releases/new?tag=vX.Y.Z&target=main&title=vX.Y.Z`
   öffnen (ggf. mit `&body=` und URL-kodierten Release-Notes), „Publish release“.
2. Der Workflow „Release“ (`.github/workflows/release.yml`) prüft Tag = `manifest.json`-Version,
   baut `kkt_kolbe.zip` und hängt Zip und `.sha256` an das Release (HACS nutzt `zip_release`).

## Nach dem Release
- [ ] Workflow „Release“ grün, `kkt_kolbe.zip` und `kkt_kolbe.zip.sha256` am Release
- [ ] HACS zeigt die neue Version an

## Manuelle Prüfung mit echtem Gerät (wenn vorhanden)

### SmartLife (Konto mit Geräten als Untereinträge)
- [ ] User Code eingeben, QR-Code wird lokal angezeigt, Scan mit SmartLife- bzw. Tuya-Smart-App
- [ ] Nur KKT-Geräte werden angeboten, bereits eingerichtete ausgeblendet
- [ ] „Gerät hinzufügen“ am Konto funktioniert ohne neue Anmeldung
- [ ] „Neu konfigurieren“ am Gerät (Adresse, Local Key, Modell) und am Konto (neu anmelden)
- [ ] Nach Update von einer Version vor 4.13.0: Migration behält Entitäts-IDs, Namen, Bereiche

### Lokal / Hybrid
- [ ] Gerät wird per UDP-Suche gefunden (auch Protokoll 3.5)
- [ ] Bedienung am Gerät erscheint in etwa 1 s in Home Assistant (Push)
- [ ] Gerät stromlos → nach drei Fehlschlägen „nicht verfügbar“, danach wieder verfügbar
