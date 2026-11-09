#!/usr/bin/env bash
# SpeedVipBot — install on a plain Linux host WITHOUT Docker.
#
# For a VPS / Linux host where you can't (or don't want to) run Docker. It installs Python + the
# project into a virtualenv, sets up PostgreSQL and Redis locally, writes .env, runs the database
# migrations and installs systemd services for the bot and the worker. It can also IMPORT a backup
# taken on a Docker server, so you can move a running bot from a server to a host with all its data.
#
# Usage (run as root on Debian/Ubuntu):
#   ./install-host.sh                       # fresh install (asks for the token and admin id)
#   ./install-host.sh --restore backup.tar.gz   # install, then import a Docker server's backup
#   BOT_TOKEN=... ADMIN_IDS=... ./install-host.sh --yes   # non-interactive
#
# Migrating a bot from a Docker server to this host:
#   1) on the Docker server:  vipbot backup          (creates backups/speedvipbot-backup-*.tar.gz)
#   2) copy that file to this host
#   3) here:  ./install-host.sh --restore /path/speedvipbot-backup-*.tar.gz
set -Eeuo pipefail

APP_DIR=${APP_DIR:-/opt/speedvipbot}
SERVICE_USER=${SERVICE_USER:-speedvipbot}
PY=${PYTHON:-python3}
ASSUME_YES=0
RESTORE_FILE=""
REPO_URL=${REPO_URL:-https://github.com/SpeedwiT/SpeedVipBot.git}
REPO_REF=${REPO_REF:-}

C_B=$'\e[1m'; C_G=$'\e[32m'; C_Y=$'\e[33m'; C_R=$'\e[31m'; C_0=$'\e[0m'
info() { printf '%s==>%s %s\n' "$C_G" "$C_0" "$*"; }
warn() { printf '%s!!%s %s\n' "$C_Y" "$C_0" "$*"; }
die()  { printf '%sxx%s %s\n' "$C_R" "$C_0" "$*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case $1 in
    --restore) RESTORE_FILE=${2:?path}; shift 2 ;;
    --yes|-y)  ASSUME_YES=1; shift ;;
    --dir)     APP_DIR=${2:?}; shift 2 ;;
    --ref)     REPO_REF=${2:?}; shift 2 ;;
    -h|--help) grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
done

[[ $EUID -eq 0 ]] || die "run as root (sudo ./install-host.sh)"
command -v apt-get >/dev/null 2>&1 || die "this installer supports Debian/Ubuntu (apt). For another distro, follow docs/HOST_INSTALL.md."

ask() { # ask VAR "prompt" [default]
  local __v=$1 __p=$2 __d=${3:-} __in=""
  if [[ -n ${!__v:-} ]]; then return 0; fi
  if [[ $ASSUME_YES == 1 ]]; then printf -v "$__v" '%s' "$__d"; return 0; fi
  read -r -p "$__p${__d:+ [$__d]}: " __in || true
  printf -v "$__v" '%s' "${__in:-$__d}"
}

rand_hex() { "$PY" -c 'import secrets;print(secrets.token_hex(24))'; }

# ---- 1) system packages ---------------------------------------------------------------
info "Installing system packages (python, postgresql, redis, git) …"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y --no-install-recommends \
  python3 python3-venv python3-dev build-essential libpq-dev git curl ca-certificates \
  postgresql postgresql-client redis-server fonts-noto-color-emoji >/dev/null
systemctl enable --now postgresql >/dev/null 2>&1 || true
systemctl enable --now redis-server >/dev/null 2>&1 || true

# ---- 2) project + virtualenv ----------------------------------------------------------
id -u "$SERVICE_USER" >/dev/null 2>&1 || useradd --system --create-home --home-dir "/home/$SERVICE_USER" --shell /usr/sbin/nologin "$SERVICE_USER"
if [[ -d $APP_DIR/.git ]]; then
  info "Updating the project in $APP_DIR …"
  git -C "$APP_DIR" fetch --depth 1 origin ${REPO_REF:+"$REPO_REF"} >/dev/null 2>&1 || true
  git -C "$APP_DIR" reset --hard "${REPO_REF:-origin/HEAD}" >/dev/null 2>&1 || git -C "$APP_DIR" pull --ff-only >/dev/null 2>&1 || true
elif [[ -f $(dirname "$0")/../requirements.txt ]]; then
  info "Copying the project into $APP_DIR …"
  mkdir -p "$APP_DIR"; cp -a "$(cd "$(dirname "$0")/.." && pwd)/." "$APP_DIR/"
else
  info "Cloning the project into $APP_DIR …"
  git clone --depth 1 ${REPO_REF:+--branch "$REPO_REF"} "$REPO_URL" "$APP_DIR" >/dev/null 2>&1 || die "clone failed (set REPO_URL / --ref, or run from a project checkout)"
fi

info "Creating the virtualenv and installing dependencies …"
"$PY" -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --quiet --upgrade pip
"$APP_DIR/.venv/bin/pip" install --quiet -r "$APP_DIR/requirements.txt"
VENV_PY="$APP_DIR/.venv/bin/python"

# ---- 3) database + redis credentials --------------------------------------------------
PG_DB=${POSTGRES_DB:-vipbot}
PG_USER=${POSTGRES_USER:-vipbot}
PG_PASS=${POSTGRES_PASSWORD:-$(rand_hex)}
REDIS_PASS=${REDIS_PASSWORD:-$(rand_hex)}
info "Setting up PostgreSQL role/database ($PG_USER / $PG_DB) …"
sudo -u postgres psql -v ON_ERROR_STOP=0 >/dev/null 2>&1 <<SQL || true
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='$PG_USER') THEN
    CREATE ROLE "$PG_USER" LOGIN PASSWORD '$PG_PASS';
  ELSE
    ALTER ROLE "$PG_USER" PASSWORD '$PG_PASS';
  END IF;
END \$\$;
SQL
sudo -u postgres psql -tc "SELECT 1 FROM pg_database WHERE datname='$PG_DB'" | grep -q 1 \
  || sudo -u postgres createdb -O "$PG_USER" "$PG_DB"

# require a password on redis
if ! grep -q "^requirepass " /etc/redis/redis.conf 2>/dev/null; then
  printf 'requirepass %s\n' "$REDIS_PASS" >>/etc/redis/redis.conf
  systemctl restart redis-server >/dev/null 2>&1 || true
else
  REDIS_PASS=$(grep "^requirepass " /etc/redis/redis.conf | awk '{print $2}')
fi

# ---- 4) .env --------------------------------------------------------------------------
ask BOT_TOKEN "Bot token (from @BotFather)"
ask ADMIN_IDS "Admin numeric id(s), comma-separated"
[[ -n ${BOT_TOKEN:-} && -n ${ADMIN_IDS:-} ]] || die "BOT_TOKEN and ADMIN_IDS are required"
SECRET_KEY=${SECRET_KEY:-$("$VENV_PY" -c 'from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())')}
TZ_VAL=${TIMEZONE:-Asia/Tehran}

if [[ ! -f $APP_DIR/.env ]]; then
  info "Writing $APP_DIR/.env …"
  umask 077
  cat >"$APP_DIR/.env" <<ENV
BOT_TOKEN=$BOT_TOKEN
ADMIN_IDS=$ADMIN_IDS
SECRET_KEY=$SECRET_KEY
POSTGRES_HOST=127.0.0.1
POSTGRES_PORT=5432
POSTGRES_DB=$PG_DB
POSTGRES_USER=$PG_USER
POSTGRES_PASSWORD=$PG_PASS
REDIS_HOST=127.0.0.1
REDIS_PORT=6379
REDIS_PASSWORD=$REDIS_PASS
TIMEZONE=$TZ_VAL
INSTALL_MODE=host
ENV
  umask 022
else
  warn "$APP_DIR/.env already exists — keeping it (edit it by hand to change settings)."
fi
chown -R "$SERVICE_USER:$SERVICE_USER" "$APP_DIR"

# ---- 5) migrations + optional data import --------------------------------------------
info "Running database migrations …"
( cd "$APP_DIR" && set -a && . ./.env && set +a && "$APP_DIR/.venv/bin/alembic" upgrade head )

if [[ -n $RESTORE_FILE ]]; then
  [[ -f $RESTORE_FILE ]] || die "backup file not found: $RESTORE_FILE"
  info "Importing data from $RESTORE_FILE (replaces all data) …"
  ( cd "$APP_DIR" && set -a && . ./.env && set +a && "$VENV_PY" -m app.tools.backup restore "$RESTORE_FILE" --yes )
fi

# ---- 6) systemd services --------------------------------------------------------------
write_unit() { # write_unit name "description" module
  cat >"/etc/systemd/system/$1.service" <<UNIT
[Unit]
Description=$2
After=network-online.target postgresql.service redis-server.service
Wants=network-online.target

[Service]
Type=simple
User=$SERVICE_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$APP_DIR/.venv/bin/python -m $3
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
}
info "Installing systemd services (speedvipbot-host-bot, speedvipbot-host-worker) …"
write_unit speedvipbot-host-bot "SpeedVipBot (bot)" app.main
write_unit speedvipbot-host-worker "SpeedVipBot (worker)" app.worker
systemctl daemon-reload
systemctl enable --now speedvipbot-host-bot speedvipbot-host-worker >/dev/null 2>&1 || true

info "${C_B}Done.${C_0} The bot and worker run as systemd services."
cat <<TIP

  Manage:
    systemctl status speedvipbot-host-bot
    systemctl restart speedvipbot-host-bot speedvipbot-host-worker
    journalctl -u speedvipbot-host-bot -f          # live logs

  Update later:
    cd $APP_DIR && git pull && .venv/bin/pip install -r requirements.txt \\
      && set -a && . ./.env && set +a && .venv/bin/alembic upgrade head \\
      && systemctl restart speedvipbot-host-bot speedvipbot-host-worker

  Full guide: docs/HOST_INSTALL.md
TIP
