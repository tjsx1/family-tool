#!/bin/bash
# Verschlüsselte Sicherung des Family Tools nach Google Drive, jede Nacht über family-tool-backup.timer.
# Passwort: ~/.config/family-tool/backup.pass. Ohne dieses Passwort ist die Sicherung wertlos, es gehört auch in einen Passwortmanager.
# Zurückholen: README.md, Abschnitt «Sicherung».
set -euo pipefail
cd "$(dirname "$0")/.."
PASS="$HOME/.config/family-tool/backup.pass"
REMOTE="${BACKUP_REMOTE:-gdrive:Family-Tool-Backup}"   # rclone-Ziel
NAME="family-tool-$(date +%F).tar.gz.gpg"
WORK=$(mktemp -d); chmod 700 "$WORK"
STEP="Vorbereiten"
finish() {
  code=$?
  rm -rf "$WORK"
  if [ $code -ne 0 ]; then
    echo "FEHLER bei: $STEP" >&2
    docker compose exec -T -e STEP="$STEP" app python - <<'PY' || true
import os
from datetime import datetime
from app import db, main, pushes
now = datetime.now()
with db.session() as c:
    for login in main.USERS:
        pushes.add(c, login, f"sicherung-{now:%Y-%m-%d}", "offen", "Sicherung fehlgeschlagen", f"Die Sicherung auf Google Drive hat heute nicht geklappt ({os.environ['STEP']}).", "uebersicht", now)
PY
  fi
}
trap finish EXIT

STEP="Datenbank kopieren"
sqlite3 -readonly data/family.db ".backup '$WORK/family.db'"
[ "$(sqlite3 "$WORK/family.db" 'PRAGMA integrity_check')" = ok ]
[ "$(sqlite3 "$WORK/family.db" 'SELECT COUNT(*)>0 FROM transactions')" = 1 ]

STEP="Verschlüsseln"
tar -C "$WORK" -cf "$WORK/all.tar" family.db
tar -rf "$WORK/all.tar" --exclude=data/backups --exclude='data/family.db*' --exclude='data/android/*.apk' \
    --exclude=node_modules --exclude=web/dist --exclude=__pycache__ --exclude=.venv --exclude=.pytest_cache .
gzip "$WORK/all.tar"
gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-file "$PASS" --symmetric --cipher-algo AES256 -o "$WORK/$NAME" "$WORK/all.tar.gz"

STEP="Hochladen"
rclone copy "$WORK/$NAME" "$REMOTE"
STEP="Prüfen"
rclone check "$WORK" "$REMOTE" --include "$NAME" --one-way

STEP="Aufräumen"   # 30 Tage alles, danach bleibt der Erste jedes Monats
rclone delete "$REMOTE" --min-age 30d --filter '- family-tool-*-01.tar.gz.gpg' --filter '+ family-tool-*.tar.gz.gpg' --filter '- *'
echo "Gesichert: $NAME ($(stat -c %s "$WORK/$NAME") Bytes)"
