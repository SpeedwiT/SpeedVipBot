#!/bin/sh
# Runs as root only long enough to make the bind-mounted backups directory writable, then drops to
# the unprivileged `vipbot` user for the real command (bot, worker, migrations, backup tool).
set -e

BACKUP_DIR="${BACKUP_DIR:-/app/backups}"

CONTROL_DIR="${CONTROL_DIR:-/app/control}"

if [ "$(id -u)" = "0" ]; then
    mkdir -p "$BACKUP_DIR" "$CONTROL_DIR"
    chown vipbot:vipbot "$BACKUP_DIR" "$CONTROL_DIR" 2>/dev/null || true
    chmod 750 "$BACKUP_DIR" "$CONTROL_DIR" 2>/dev/null || true
    export HOME=/home/vipbot
    exec setpriv --reuid=vipbot --regid=vipbot --init-groups "$@"
fi

exec "$@"
