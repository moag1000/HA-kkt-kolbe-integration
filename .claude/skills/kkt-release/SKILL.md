---
name: kkt-release
description: Release der KKT-Kolbe-Integration vorbereiten (Version in vier Dateien, CHANGELOG, Release-Notes auf Deutsch, Release-PR) und Michel einen vorausgefüllten Link zum Veröffentlichen geben. Nutzen, wenn ein Release ansteht.
---

# Release vorbereiten

Cloud-Sessions können keine Tags pushen und keine GitHub-Releases anlegen (403). Michel
veröffentlicht selbst; der Workflow `release.yml` baut danach `kkt_kolbe.zip` und hängt es an.

## 1. Version festlegen
- SemVer: neue Funktionen → Minor, nur Fixes → Patch. Seit 4.9.0 installiert HACS nur
  Zip-Releases.
- Version in **allen vier** Dateien setzen: `custom_components/kkt_kolbe/manifest.json`,
  `custom_components/kkt_kolbe/const.py` (`VERSION`), `pyproject.toml`, `info.md`.
  `release.yml` bricht ab, wenn Tag und `manifest.json` nicht übereinstimmen.

## 2. CHANGELOG
- `## [Unreleased]` in `## [X.Y.Z] - JJJJ-MM-TT` umbenennen, darüber ein leeres `## [Unreleased]`.
- Breaking/riskante Punkte nach oben und fett: Migration ohne Downgrade („Vor dem Update ein
  Backup machen“), Sicherheitshinweise (z. B. Local Key neu erzeugen), neue Mindestversion HA.
- Ungeprüfte Geräteprofile als „noch nicht an einem echten Gerät getestet“ kennzeichnen.

- Highlights in `README.md` und `info.md` und die Seite `TROUBLESHOOTING.md` gegen den CHANGELOG prüfen.
  Keine Versionsnummer in die Überschrift schreiben, sie veraltet unbemerkt (stand bis 4.13.3 auf v4.9 bzw. v4.6).

## 3. Release-PR
- Branch, Commit „Release X.Y.Z“, PR mit Vorlage. Mergen, sobald CI grün ist (Michels
  dauerhafte Freigabe „merge when green“).

## 4. Release-Notes und Link für Michel
- Kurzfassung auf Deutsch in `/mnt/project-files/releases/vX.Y.Z.md` (Projektordner):
  Warnhinweise oben, dann Geändert/Behoben/Entfernt aus Nutzersicht, Link auf CHANGELOG.
- Vorausgefüllter Link (Body URL-kodiert, unter ~8 KB bleiben, sonst kürzen):
  `https://github.com/moag1000/HA-kkt-kolbe-integration/releases/new?tag=vX.Y.Z&target=main&title=vX.Y.Z&body=<kodiert>`
  ```bash
  python3 -c "import sys,urllib.parse;print(urllib.parse.quote(open(sys.argv[1]).read()))" notes.md
  ```
- Michel klickt „Publish release“. Danach prüfen: Workflow „Release“ grün, `kkt_kolbe.zip`
  und `.sha256` am Release.
