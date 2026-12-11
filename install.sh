#!/usr/bin/env bash
# SpeedVipBot one-line installer for Ubuntu 22.04 / 24.04 / 26.04.
#
# Customers install from the seller's license server with their license code:
#   bash <(curl -fsSL http://<seller license server>/install)
# The seller installs from GitHub with the signing key (the bot then runs without a license and serves
# the license server):
#   bash <(curl -fsSL https://raw.githubusercontent.com/SpeedwiT/SpeedVipBot/HEAD/install.sh)
#
# It installs the prerequisites (ca-certificates, curl, git, openssl, gzip, Docker Engine + Compose),
# configures a Docker Hub mirror when Docker Hub is blocked, downloads the bot, creates .env (asks for
# the bot token, admin IDs and an optional OpenRouter key; generates passwords and keys), starts the
# containers and installs the `SpeediT` command. Running it again is safe: it updates the code and
# never overwrites existing secrets.
#
# Options (or environment variables):
#   --branch NAME       VIPBOT_BRANCH   git branch (default: the repository's default branch)
#   --dir PATH          VIPBOT_DIR      install directory (default /opt/SpeedVipBot)
#   --repo URL          VIPBOT_REPO     git repository (default https://github.com/SpeedwiT/SpeedVipBot.git;
#                                       a local path or file:// URL works too)
#   --license CODE      VIPBOT_LICENSE_CODE       customer: the license code (asked when missing)
#   --signing-key KEY   VIPBOT_SIGNING_KEY        seller: the signing key (asked when missing)
#   --public-url URL    VIPBOT_PUBLIC_URL         seller: public address of the license server
#   --non-interactive   VIPBOT_NONINTERACTIVE=1   never ask; values come from the variables below
# Environment:
#   BOT_TOKEN, ADMIN_IDS, OPENROUTER_API_KEY   values for .env (asked for when missing)
#   VIPBOT_SKIP_DOCKER_INSTALL=1   do not install Docker (it must already be installed)
#   VIPBOT_SKIP_START=1            configure only; do not build and start the containers
#   VIPBOT_REGISTRY_MIRRORS        Docker Hub mirrors used when Docker Hub is blocked
#                                  (space separated, default https://mirror.gcr.io)
# Test-only:
#   VIPBOT_ALLOW_NONROOT=1         skip the root check
#   VIPBOT_BIN_DIR                 where the SpeediT symlink is created (default /usr/local/bin)
#   VIPBOT_TTY                     file that answers the questions instead of /dev/tty
#   VIPBOT_DOCKER_DAEMON_JSON      Docker daemon config (default /etc/docker/daemon.json)
#   VIPBOT_WAIT_INTERVAL           seconds between start-up checks (default 3)
#   VIPBOT_ALLOW_UNLICENSED=1      git install without the signing key (the bot then asks for a license)
#   VIPBOT_SKIP_AGENT=1            do not install the updater agent (systemd path unit / cron)

if [ -z "${BASH_VERSINFO:-}" ] || [ "${BASH_VERSINFO[0]}" -lt 4 ]; then
  echo "This installer needs bash 4 or newer: bash <(curl -fsSL ...)" >&2
  exit 1
fi

set -Eeuo pipefail
export LC_ALL=C
# The code must stay readable for the container user (uid 1000) whatever root's umask is.
umask 022

readonly DEFAULT_REPO="https://github.com/SpeedwiT/SpeedVipBot.git"
readonly RAW_URL="https://raw.githubusercontent.com/SpeedwiT/SpeedVipBot/HEAD/install.sh"
readonly TG_API="https://api.telegram.org"
readonly TOKEN_RE='^[0-9]{5,}:[A-Za-z0-9_-]{30,}$'
readonly SUPPORTED_UBUNTU="22.04 24.04 26.04"

REPO=${VIPBOT_REPO:-$DEFAULT_REPO}
# The seller's license server fills this in when it serves the installer (GET /install).
LICENSE_SERVER=${VIPBOT_LICENSE_SERVER:-}
LICENSE_CODE=${VIPBOT_LICENSE_CODE:-}
SIGNING_KEY=${VIPBOT_SIGNING_KEY:-}
GITHUB_TOKEN=${VIPBOT_GITHUB_TOKEN:-}
PUBLIC_URL=${VIPBOT_PUBLIC_URL:-}
MODE=git
VENDOR_BOT=""
BRANCH=${VIPBOT_BRANCH:-}
INSTALL_DIR=${VIPBOT_DIR:-/opt/SpeedVipBot}
BIN_DIR=${VIPBOT_BIN_DIR:-/usr/local/bin}
NONINTERACTIVE=${VIPBOT_NONINTERACTIVE:-0}
ENV_FILE=""
BOT_USERNAME=""
STARTED=0
HTTP_CODE=""
HTTP_BODY=""
TG_USERNAME=""
TG_ERROR=""

if [[ -t 1 && -z ${NO_COLOR:-} && ${TERM:-dumb} != dumb ]]; then
  C_RESET=$'\e[0m' C_BOLD=$'\e[1m' C_RED=$'\e[31m' C_GREEN=$'\e[32m' C_YELLOW=$'\e[33m' C_CYAN=$'\e[36m'
else
  C_RESET="" C_BOLD="" C_RED="" C_GREEN="" C_YELLOW="" C_CYAN=""
fi

info() { printf '%s\n' "$*"; }
ok() { printf '%s[OK]%s %s\n' "$C_GREEN" "$C_RESET" "$*"; }
warn() { printf '%s[!]%s %s\n' "$C_YELLOW" "$C_RESET" "$*" >&2; }
err() { printf '%s[ERROR]%s %s\n' "$C_RED" "$C_RESET" "$*" >&2; }
die() {
  err "$*"
  exit 1
}
step() { printf '\n%s==> %s%s\n' "$C_BOLD$C_CYAN" "$*" "$C_RESET"; }

on_error() {
  err "The installation stopped unexpectedly (exit code $1, line $2: $3)."
  err "Fix the problem above and run the installer again; it is safe to re-run."
}
trap 'on_error $? $LINENO "$BASH_COMMAND"' ERR

usage() {
  cat <<EOF
SpeedVipBot installer

Usage: install.sh [--branch NAME] [--dir PATH] [--repo URL] [--license CODE] [--signing-key KEY]
                  [--public-url URL] [--non-interactive]

  --branch NAME       git branch to install (default: the repository's default branch)
  --dir PATH          install directory (default: /opt/SpeedVipBot)
  --repo URL          git repository (default: $DEFAULT_REPO)
  --license CODE      license code (customers installing from the seller's license server)
  --signing-key KEY   seller's signing key (installing from GitHub)
  --public-url URL    seller: address customers use to reach the license server
  --non-interactive   do not ask questions; use BOT_TOKEN, ADMIN_IDS and OPENROUTER_API_KEY
  -h, --help          show this help
EOF
}

# ----------------------------------------------------------------------------- input

open_tty() {
  local tty=${VIPBOT_TTY:-/dev/tty}
  if [[ $NONINTERACTIVE == 1 ]]; then
    return 0
  fi
  if [[ -r $tty ]] && (: <"$tty") 2>/dev/null; then
    exec 3<"$tty"
  else
    die "No terminal is available for the setup questions. Run the installer in an SSH terminal, or set VIPBOT_NONINTERACTIVE=1 together with BOT_TOKEN and ADMIN_IDS."
  fi
}

# ask VAR PROMPT - read an answer from the terminal (never from stdin, so `curl | bash` works).
ask() {
  local __answer
  printf '%s' "$2"
  if ! IFS= read -r __answer <&3; then
    printf '\n'
    die "No answer received; installation aborted."
  fi
  __answer=${__answer%$'\r'}
  if [[ -n ${VIPBOT_TTY:-} ]]; then
    printf '%s\n' "$__answer"
  fi
  __answer=${__answer#"${__answer%%[![:space:]]*}"}
  __answer=${__answer%"${__answer##*[![:space:]]}"}
  printf -v "$1" '%s' "$__answer"
}

# choose QUESTION YES_LABEL NO_LABEL - numeric question: 1 = yes, 0 = no.
choose() {
  local answer
  while true; do
    printf '%s\n 1) %s\n 0) %s\n' "$1" "$2" "$3"
    ask answer "Select an option: "
    case $answer in
      1) return 0 ;;
      0) return 1 ;;
      *) warn "Invalid option" ;;
    esac
  done
}

# ----------------------------------------------------------------------------- .env helpers

env_unquote() {
  local v=$1
  v=${v#"${v%%[![:space:]]*}"}
  case $v in
    \"*)
      v=${v:1}
      v=${v%\"*}
      v=${v//\\\"/\"}
      v=${v//\\\\/\\}
      ;;
    \'*)
      v=${v:1}
      v=${v%%\'*}
      ;;
    *)
      v=${v%%[[:space:]]#*}
      v=${v%"${v##*[![:space:]]}"}
      ;;
  esac
  printf '%s' "$v"
}

env_get() {
  local key=$1 line raw="" found=0
  local re="^[[:space:]]*(export[[:space:]]+)?${key}[[:space:]]*=(.*)$"
  if [[ -r $ENV_FILE ]]; then
    while IFS= read -r line || [[ -n $line ]]; do
      line=${line%$'\r'}
      if [[ $line =~ $re ]]; then
        raw=${BASH_REMATCH[2]}
        found=1
      fi
    done <"$ENV_FILE"
  fi
  if [[ $found == 1 ]]; then
    env_unquote "$raw"
  fi
  printf '\n'
}

env_has() {
  local re="^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*="
  grep -Eq -- "$re" "$ENV_FILE"
}

env_quote() {
  local v=$1
  if [[ $v == *$'\n'* || $v == *$'\r'* ]]; then
    return 1
  fi
  if [[ -z $v || $v =~ ^[A-Za-z0-9_./:@,+=-]+$ ]]; then
    printf '%s' "$v"
  elif [[ $v != *"'"* ]]; then
    printf "'%s'" "$v"
  else
    return 1
  fi
}

# env_set KEY VALUE - replace (or append) the KEY line; comments and other lines are kept.
env_set() {
  local key=$1 quoted tmp
  quoted=$(env_quote "$2") || die "The value for $key contains characters that cannot be stored in .env."
  tmp=$(mktemp "$INSTALL_DIR/.env.tmp.XXXXXX")
  chmod 600 -- "$tmp"
  VB_KEY=$key VB_LINE="$key=$quoted" awk '
    BEGIN { key = ENVIRON["VB_KEY"]; line = ENVIRON["VB_LINE"]; done = 0 }
    {
      raw = $0
      sub(/\r$/, "", raw)
      if (raw ~ ("^[ \t]*(export[ \t]+)?" key "[ \t]*=")) {
        if (!done) { print line; done = 1 }
        next
      }
      print
    }
    END { if (!done) print line }
  ' "$ENV_FILE" >"$tmp"
  mv -f -- "$tmp" "$ENV_FILE"
  chmod 600 -- "$ENV_FILE"
}

# ----------------------------------------------------------------------------- validation / HTTP

valid_token() { [[ $1 =~ $TOKEN_RE ]]; }

normalize_ids() {
  local raw=${1//[[:space:]]/} part out="" seen=","
  local -a parts=()
  raw=${raw//،/,}
  IFS=',' read -r -a parts <<<"$raw"
  for part in "${parts[@]}"; do
    if [[ -z $part ]]; then
      continue
    fi
    if [[ ! $part =~ ^[0-9]{1,15}$ ]] || ((10#$part == 0)); then
      return 1
    fi
    part=$((10#$part))
    if [[ $seen != *",$part,"* ]]; then
      seen+="$part,"
      out+="${out:+,}$part"
    fi
  done
  if [[ -z $out ]]; then
    return 1
  fi
  printf '%s\n' "$out"
}

valid_fernet() { [[ $1 =~ ^[A-Za-z0-9_-]{43}=$ ]]; }

# http_request URL [curl args...] - sets HTTP_CODE (000 = unreachable) and HTTP_BODY. The URL goes
# through curl's config on stdin so that the bot token never shows up in the process list.
http_request() {
  local url=$1 out
  shift
  out=$(printf 'url = "%s"\n' "$url" | curl -sS --connect-timeout 10 -K - -w '\n%{http_code}' "$@" 2>&1) || true
  HTTP_CODE=${out##*$'\n'}
  HTTP_BODY=${out%$'\n'*}
  if [[ ! $HTTP_CODE =~ ^[0-9]{3}$ ]]; then
    HTTP_CODE=000
  fi
}

json_string() {
  local re="\"$1\"[[:space:]]*:[[:space:]]*\"([^\"]*)\""
  if [[ $2 =~ $re ]]; then
    printf '%s\n' "${BASH_REMATCH[1]}"
  fi
}

# tg_get_me TOKEN - 0: valid (TG_USERNAME set), 1: rejected by Telegram, 2: Telegram not reachable.
tg_get_me() {
  TG_USERNAME=""
  TG_ERROR=""
  http_request "$TG_API/bot$1/getMe" --max-time 20
  if [[ $HTTP_CODE == 200 && $HTTP_BODY =~ \"ok\"[[:space:]]*:[[:space:]]*true ]]; then
    TG_USERNAME=$(json_string username "$HTTP_BODY")
    return 0
  fi
  TG_ERROR=$(json_string description "$HTTP_BODY")
  TG_ERROR=${TG_ERROR:-HTTP $HTTP_CODE}
  if [[ $HTTP_CODE == 401 || $HTTP_CODE == 404 ]]; then
    return 1
  fi
  return 2
}

# ----------------------------------------------------------------------------- steps

parse_args() {
  while (($# > 0)); do
    case $1 in
      --branch | --dir | --repo | --license | --signing-key | --public-url | --github-token)
        if (($# < 2)) || [[ -z $2 ]]; then
          die "$1 needs a value (see --help)."
        fi
        case $1 in
          --branch) BRANCH=$2 ;;
          --dir) INSTALL_DIR=$2 ;;
          --repo) REPO=$2 ;;
          --license) LICENSE_CODE=$2 ;;
          --signing-key) SIGNING_KEY=$2 ;;
          --github-token) GITHUB_TOKEN=$2 ;;
          --public-url) PUBLIC_URL=$2 ;;
        esac
        shift 2
        ;;
      --branch=*)
        BRANCH=${1#*=}
        shift
        ;;
      --dir=*)
        INSTALL_DIR=${1#*=}
        shift
        ;;
      --repo=*)
        REPO=${1#*=}
        shift
        ;;
      --non-interactive | -y)
        NONINTERACTIVE=1
        shift
        ;;
      -h | --help)
        usage
        exit 0
        ;;
      *) die "Unknown option: $1 (see --help)" ;;
    esac
  done
  if [[ -z $INSTALL_DIR ]]; then
    die "The install directory must not be empty."
  fi
  if [[ $INSTALL_DIR != /* ]]; then
    INSTALL_DIR="$PWD/$INSTALL_DIR"
  fi
  INSTALL_DIR=${INSTALL_DIR%/}
  if [[ -z $INSTALL_DIR || $INSTALL_DIR == / ]]; then
    die "Refusing to install into /."
  fi
  ENV_FILE="$INSTALL_DIR/.env"
  LICENSE_SERVER=${LICENSE_SERVER%/}
  if [[ -n $LICENSE_SERVER ]]; then
    MODE=package
  fi
}

check_root() {
  if [[ $EUID -ne 0 && ${VIPBOT_ALLOW_NONROOT:-0} != 1 ]]; then
    err "The installer must run as root."
    info "Switch to root with 'sudo -i' and run the install command again, or use:"
    info "  curl -fsSL $RAW_URL | sudo bash"
    exit 1
  fi
}

check_os() {
  local id="" version="" pretty=""
  step "Checking the operating system"
  if [[ -r /etc/os-release ]]; then
    # shellcheck disable=SC1091
    id=$(. /etc/os-release 2>/dev/null && printf '%s' "${ID:-}") || id=""
    # shellcheck disable=SC1091
    version=$(. /etc/os-release 2>/dev/null && printf '%s' "${VERSION_ID:-}") || version=""
    # shellcheck disable=SC1091
    pretty=$(. /etc/os-release 2>/dev/null && printf '%s' "${PRETTY_NAME:-}") || pretty=""
  fi
  if [[ $id == ubuntu && " $SUPPORTED_UBUNTU " == *" $version "* ]]; then
    ok "${pretty:-Ubuntu $version} is supported."
    return 0
  fi
  warn "Detected ${pretty:-an unknown system}. SpeedVipBot supports Ubuntu ${SUPPORTED_UBUNTU// //}."
  if [[ $NONINTERACTIVE == 1 ]]; then
    warn "Continuing anyway (non-interactive mode)."
    return 0
  fi
  if ! choose "Continue on this system anyway?" "Continue anyway" "Abort"; then
    die "Installation aborted."
  fi
}

apt_get() {
  DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 -q "$@" </dev/null
}

install_packages() {
  local cmd missing=""
  step "Installing the required packages"
  if command -v apt-get >/dev/null 2>&1; then
    if ! apt_get update; then
      warn "apt-get update reported errors; trying to install the packages anyway."
    fi
    if ! apt_get install -y --no-install-recommends ca-certificates curl git openssl gzip; then
      warn "apt-get could not install every package."
    fi
  else
    warn "apt-get was not found; make sure ca-certificates, curl, git, openssl and gzip are installed."
  fi
  for cmd in curl git openssl gzip awk; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
      missing+=" $cmd"
    fi
  done
  if [[ -n $missing ]]; then
    die "Missing required commands:$missing"
  fi
  ok "ca-certificates, curl, git, openssl and gzip are installed."
}

docker_wait() {
  local i
  for ((i = 0; i < 30; i++)); do
    if docker info >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  return 1
}

restart_docker() {
  if command -v systemctl >/dev/null 2>&1; then
    systemctl restart docker </dev/null
  else
    service docker restart </dev/null
  fi
}

install_docker() {
  local script version
  step "Installing Docker"
  if [[ ${VIPBOT_SKIP_DOCKER_INSTALL:-0} == 1 ]]; then
    info "Skipping the Docker installation (VIPBOT_SKIP_DOCKER_INSTALL=1)."
    if ! command -v docker >/dev/null 2>&1; then
      die "Docker is not installed."
    fi
    return 0
  fi
  if ! command -v docker >/dev/null 2>&1; then
    info "Installing Docker Engine with the official script (get.docker.com) ..."
    script=$(mktemp)
    if curl -fsSL --max-time 120 https://get.docker.com -o "$script" && sh "$script" </dev/null; then
      ok "Docker Engine installed."
    else
      warn "The official Docker script failed; installing Ubuntu's docker.io and docker-compose-v2 packages instead."
      apt_get install -y docker.io docker-compose-v2 || apt_get install -y docker.io ||
        die "Docker could not be installed. Install Docker manually (https://docs.docker.com/engine/install/ubuntu/) and run the installer again."
    fi
    rm -f -- "$script"
  fi
  if ! docker compose version >/dev/null 2>&1; then
    info "Installing the Docker Compose plugin ..."
    apt_get install -y docker-compose-plugin || apt_get install -y docker-compose-v2 ||
      die "Docker Compose could not be installed."
  fi
  if command -v systemctl >/dev/null 2>&1; then
    systemctl enable --now docker </dev/null || warn "Could not enable the docker service with systemctl."
  fi
  if ! docker_wait; then
    die "The Docker daemon is not running (check: systemctl status docker)."
  fi
  version=$(docker version --format '{{.Server.Version}}' 2>/dev/null) || version="?"
  ok "Docker $version with Compose $(docker compose version --short 2>/dev/null || echo '?') is ready."
}

docker_hub_ok() {
  local -a pull=(docker pull -q hello-world)
  if command -v timeout >/dev/null 2>&1; then
    pull=(timeout 120 "${pull[@]}")
  fi
  if "${pull[@]}" >/dev/null 2>&1 </dev/null; then
    docker image rm hello-world >/dev/null 2>&1 || true
    return 0
  fi
  return 1
}

# configure_mirrors - merge registry mirrors into daemon.json. 0: changed, 10: already set, other: failed.
configure_mirrors() {
  local file=${VIPBOT_DOCKER_DAEMON_JSON:-/etc/docker/daemon.json} rc=0 m sep=""
  local -a mirrors=()
  read -r -a mirrors <<<"${VIPBOT_REGISTRY_MIRRORS:-https://mirror.gcr.io}"
  mkdir -p -- "$(dirname -- "$file")"
  if [[ -s $file ]]; then
    cp -p -- "$file" "$file.bak.$(date +%Y%m%d%H%M%S)"
  fi
  if command -v python3 >/dev/null 2>&1; then
    python3 -I - "$file" "${mirrors[@]}" <<'PY' || rc=$?
import json, os, sys, tempfile

path, mirrors = sys.argv[1], sys.argv[2:]
data = {}
if os.path.exists(path) and os.path.getsize(path) > 0:
    try:
        with open(path) as fh:
            data = json.load(fh)
    except ValueError:
        sys.exit(3)
if not isinstance(data, dict):
    sys.exit(3)
current = data.get("registry-mirrors") or []
if not isinstance(current, list):
    sys.exit(3)
added = [m for m in mirrors if m not in current]
if not added:
    sys.exit(10)
data["registry-mirrors"] = current + added
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)))
with os.fdopen(fd, "w") as fh:
    json.dump(data, fh, indent=2)
    fh.write("\n")
os.chmod(tmp, 0o644)
os.replace(tmp, path)
PY
    return "$rc"
  fi
  if [[ -s $file ]]; then
    return 3
  fi
  {
    printf '{\n  "registry-mirrors": ['
    for m in "${mirrors[@]}"; do
      printf '%s"%s"' "$sep" "$m"
      sep=", "
    done
    printf ']\n}\n'
  } >"$file"
  return 0
}

check_docker_hub() {
  local rc=0
  step "Checking access to Docker Hub"
  if docker_hub_ok; then
    ok "Docker Hub is reachable."
    return 0
  fi
  warn "Docker Hub is not reachable from this server (blocked, filtered or rate limited)."
  info "Configuring a Docker Hub mirror (${VIPBOT_REGISTRY_MIRRORS:-https://mirror.gcr.io}) ..."
  configure_mirrors || rc=$?
  case $rc in
    0)
      ok "Mirror added to ${VIPBOT_DOCKER_DAEMON_JSON:-/etc/docker/daemon.json}; restarting Docker ..."
      restart_docker || warn "Could not restart Docker."
      docker_wait || warn "Docker did not come back after the restart."
      ;;
    10) info "The mirror is already configured." ;;
    *)
      warn "Could not update ${VIPBOT_DOCKER_DAEMON_JSON:-/etc/docker/daemon.json} automatically (invalid JSON?)."
      warn "Add  \"registry-mirrors\": [\"https://mirror.gcr.io\"]  to it and run: systemctl restart docker"
      ;;
  esac
  if docker_hub_ok; then
    ok "Docker images can be downloaded through the mirror."
  else
    warn "Docker images still cannot be downloaded; the installation may fail. Check the server's network."
  fi
}

# git_header - 'http.extraheader=AUTHORIZATION: basic <b64>' from GITHUB_TOKEN, for a PRIVATE repo (seller).
git_header() {
  local token=$GITHUB_TOKEN
  if [[ -z $token && -f $ENV_FILE ]]; then
    token=$(env_get GITHUB_TOKEN 2>/dev/null) || token=""
  fi
  [[ -n $token ]] || return 1
  printf 'http.extraheader=AUTHORIZATION: basic %s' "$(printf 'x-access-token:%s' "$token" | base64 | tr -d '\n')"
}

gitc() {
  local header
  if header=$(git_header); then
    git -c safe.directory="$INSTALL_DIR" -c "$header" -C "$INSTALL_DIR" "$@"
  else
    git -c safe.directory="$INSTALL_DIR" -C "$INSTALL_DIR" "$@"
  fi
}

fetch_code() {
  local current header
  local -a clone=(git clone)
  if header=$(git_header); then
    clone=(git -c "$header" clone)
  fi
  step "Downloading SpeedVipBot"
  export GIT_TERMINAL_PROMPT=0
  if [[ -d $INSTALL_DIR/.git ]]; then
    info "SpeedVipBot is already in $INSTALL_DIR; updating it ..."
    if [[ -n $BRANCH ]]; then
      current=$(gitc rev-parse --abbrev-ref HEAD 2>/dev/null) || current=""
      if [[ $current != "$BRANCH" ]]; then
        gitc fetch --quiet origin </dev/null || warn "git fetch failed."
        gitc checkout "$BRANCH" </dev/null || warn "Could not switch to the branch $BRANCH."
      fi
    fi
    if gitc pull --ff-only </dev/null; then
      ok "Code updated to commit $(gitc rev-parse --short HEAD)."
    else
      warn "Could not update the code (local changes or no network); continuing with the installed version."
    fi
  else
    if [[ -e $INSTALL_DIR && ! -d $INSTALL_DIR ]]; then
      die "$INSTALL_DIR exists and is not a directory."
    fi
    if [[ -d $INSTALL_DIR ]] && [[ -n $(ls -A -- "$INSTALL_DIR" 2>/dev/null) ]]; then
      die "$INSTALL_DIR already exists and is not a SpeedVipBot checkout. Remove it or choose another directory with --dir."
    fi
    if [[ -n $BRANCH ]]; then
      clone+=(--branch "$BRANCH")
    fi
    mkdir -p -- "$(dirname -- "$INSTALL_DIR")"
    if ! "${clone[@]}" -- "$REPO" "$INSTALL_DIR" </dev/null; then
      die "Could not download SpeedVipBot from $REPO${BRANCH:+ (branch $BRANCH)}."
    fi
    ok "Downloaded into $INSTALL_DIR (commit $(gitc rev-parse --short HEAD))."
  fi
  if [[ ! -f $INSTALL_DIR/docker-compose.yml || ! -f $INSTALL_DIR/.env.example ]]; then
    die "The downloaded code is incomplete (docker-compose.yml or .env.example is missing)."
  fi
}

# ----------------------------------------------------------------------------- license (customers)

# license_api PATH JSON [OUTFILE] - POST to the seller's license server; sets HTTP_CODE and HTTP_BODY.
license_api() {
  local path=$1 body=$2 out=${3:-}
  if [[ -n $out ]]; then
    HTTP_CODE=$(curl -sS --connect-timeout 15 --max-time 600 -o "$out" -w '%{http_code}' \
      -H 'Content-Type: application/json' --data "$body" "$LICENSE_SERVER$path" 2>/dev/null) || HTTP_CODE=000
    HTTP_BODY=""
    if [[ $HTTP_CODE != 200 && -f $out ]]; then
      HTTP_BODY=$(head -c 4000 "$out")
    fi
    if [[ ! $HTTP_CODE =~ ^[0-9]{3}$ ]]; then
      HTTP_CODE=000
    fi
  else
    http_request "$LICENSE_SERVER$path" --max-time 30 -H 'Content-Type: application/json' --data "$body"
  fi
}

license_refusal() {
  local code message
  code=$(json_string error "$HTTP_BODY")
  message=$(json_string message "$HTTP_BODY")
  printf '%s' "${message:-HTTP $HTTP_CODE}${code:+ ($code)}"
}

valid_license() { [[ $1 =~ ^SVL-[A-Za-z0-9_-]{20,400}$ ]]; }

setup_license() {
  local code=${LICENSE_CODE//[[:space:]]/}
  step "Checking the license"
  info "License server: $LICENSE_SERVER"
  if [[ -z $code ]]; then
    code=$(env_get LICENSE_CODE 2>/dev/null) || code=""
  fi
  while true; do
    if [[ -z $code ]]; then
      if [[ $NONINTERACTIVE == 1 ]]; then
        die "The license code is required (VIPBOT_LICENSE_CODE=SVL-... or --license)."
      fi
      info "Enter the license code you received from the seller (it starts with SVL-)."
      ask code "License code: "
      code=${code//[[:space:]]/}
      continue
    fi
    if ! valid_license "$code"; then
      err "That is not a license code (it starts with SVL-)."
      [[ $NONINTERACTIVE == 1 ]] && exit 1
      code=""
      continue
    fi
    license_api /api/v1/verify "{\"code\":\"$code\"}"
    if [[ $HTTP_CODE == 200 && $HTTP_BODY =~ \"ok\"[[:space:]]*:[[:space:]]*true ]]; then
      LICENSE_CODE=$code
      VENDOR_BOT=$(json_string vendor_bot "$HTTP_BODY")
      ok "The license code is valid."
      return 0
    fi
    if [[ $HTTP_CODE == 000 ]]; then
      die "Could not reach the license server ($LICENSE_SERVER). Check this server's internet connection and try again."
    fi
    err "The license server refused the code: $(license_refusal)"
    [[ $NONINTERACTIVE == 1 ]] && exit 1
    code=""
  done
}

# replace_code SRC DST - put the new code in DST, keeping settings, data and local files.
replace_code() {
  local src=$1 dst=$2 name
  local -a keep=(.env .env.bak backups control .previous docker-compose.override.yml docker-compose.license.yml)
  shopt -s dotglob nullglob
  for name in "$dst"/*; do
    case " ${keep[*]} " in
      *" $(basename -- "$name") "*) continue ;;
    esac
    rm -rf -- "$name"
  done
  shopt -u dotglob nullglob
  cp -a -- "$src/." "$dst/"
}

looks_like_vipbot() {
  [[ -f $INSTALL_DIR/.install-mode || -d $INSTALL_DIR/.git || -f $INSTALL_DIR/docker-compose.yml || -d $INSTALL_DIR/app ]]
}

fetch_package() {
  local tmp
  step "Downloading SpeedVipBot"
  if [[ -e $INSTALL_DIR && ! -d $INSTALL_DIR ]]; then
    die "$INSTALL_DIR exists and is not a directory."
  fi
  if [[ -d $INSTALL_DIR && -n $(ls -A -- "$INSTALL_DIR" 2>/dev/null) ]] && ! looks_like_vipbot; then
    die "$INSTALL_DIR already exists and is not a SpeedVipBot installation. Remove it or choose another directory with --dir."
  fi
  if [[ -d $INSTALL_DIR/.git ]]; then
    # a bot first installed from GitHub (git mode): switch it to license-based updates so it can keep
    # updating now that the repository is private. Settings, backups and the database (docker volumes) are kept.
    warn "Converting this GitHub installation to license-based updates (your settings and data are kept)."
    rm -rf -- "$INSTALL_DIR/.git"
  fi
  tmp=$(mktemp -d)
  license_api /api/v1/package "{\"code\":\"$LICENSE_CODE\"}" "$tmp/package.tar.gz"
  if [[ $HTTP_CODE != 200 ]]; then
    rm -rf -- "$tmp"
    die "The license server refused the download: $(license_refusal)"
  fi
  if ! tar -xzf "$tmp/package.tar.gz" -C "$tmp" || [[ ! -f $tmp/SpeedVipBot/docker-compose.yml ]]; then
    rm -rf -- "$tmp"
    die "The downloaded package is damaged; run the installer again."
  fi
  mkdir -p -- "$INSTALL_DIR"
  replace_code "$tmp/SpeedVipBot" "$INSTALL_DIR"
  rm -rf -- "$tmp"
  ok "Downloaded into $INSTALL_DIR (build $(cat "$INSTALL_DIR/BUILD" 2>/dev/null || echo unknown))."
}

# check_license_for_bot TOKEN - the code must not belong to another bot.
check_license_for_bot() {
  local bot_id=${1%%:*}
  license_api /api/v1/verify "{\"code\":\"$LICENSE_CODE\",\"bot_id\":$bot_id}"
  if [[ $HTTP_CODE == 200 ]]; then
    return 0
  fi
  if [[ $HTTP_CODE == 000 ]]; then
    warn "Could not reach the license server to check the code for this bot; the bot checks it at start."
    return 0
  fi
  die "This license code cannot be used with this bot: $(license_refusal)"
}

# ----------------------------------------------------------------------------- seller

valid_signing_key() { [[ $1 =~ ^[A-Za-z0-9_-]{43}=?$ ]]; }

setup_seller() {
  local key=${SIGNING_KEY//[[:space:]]/} current
  current=$(env_get LICENSE_SIGNING_KEY)
  if [[ -z $key && -n $current ]]; then
    info "Keeping the seller signing key."
  else
    if [[ -z $key ]]; then
      if [[ ${VIPBOT_ALLOW_UNLICENSED:-0} == 1 ]]; then
        warn "No signing key: this bot will ask for a license code in Telegram."
        return 0
      fi
      if [[ $NONINTERACTIVE == 1 ]]; then
        die "This installer is for the seller of SpeedVipBot (VIPBOT_SIGNING_KEY is required). Customers install with the link they received with their license."
      fi
      info "This installer is for the seller of SpeedVipBot. Customers install with the link they"
      info "received with their license code."
      while true; do
        ask key "Seller signing key: "
        key=${key//[[:space:]]/}
        if valid_signing_key "$key"; then
          break
        fi
        err "Invalid signing key (43 characters of letters, digits, - and _)."
      done
    fi
    if ! valid_signing_key "$key"; then
      die "Invalid signing key (43 characters of letters, digits, - and _)."
    fi
    env_set LICENSE_SIGNING_KEY "$key"
    ok "Seller signing key saved: this bot runs without a license and serves the license server."
  fi
  if [[ -n $GITHUB_TOKEN ]]; then
    env_set GITHUB_TOKEN "$GITHUB_TOKEN"
    ok "GitHub token saved: updates can be fetched from your private repository."
  elif [[ $MODE == git && $NONINTERACTIVE != 1 && -z $(env_get GITHUB_TOKEN) ]]; then
    local token=""
    info "If your GitHub repository is PRIVATE, paste a token with read access so this bot can update"
    info "(leave empty if the repository is public):"
    ask token "GitHub token (optional): "
    token=${token//[[:space:]]/}
    if [[ -n $token ]]; then
      env_set GITHUB_TOKEN "$token"
      GITHUB_TOKEN=$token
      ok "GitHub token saved."
    fi
  fi
  setup_license_server
}

write_license_compose() {
  cat >"$INSTALL_DIR/docker-compose.license.yml" <<EOF
# Seller only: publishes the license server; customers install from it (SpeediT -> Settings changes it).
services:
  bot:
    ports:
      - "$1:$1"
EOF
}

setup_license_server() {
  local url=${PUBLIC_URL:-} port ip default
  port=$(env_get LICENSE_SERVER_PORT)
  port=${port:-8787}
  url=${url:-$(env_get LICENSE_PUBLIC_URL)}
  if [[ -z $url ]]; then
    ip=$(curl -fsS --max-time 8 https://api.ipify.org 2>/dev/null </dev/null) || ip=""
    default="http://${ip:-SERVER-IP}:$port"
    if [[ $NONINTERACTIVE == 1 ]]; then
      url=$default
    else
      info "Customers download and activate the bot from this server (port $port must be reachable)."
      ask url "Public address of the license server [$default]: "
      url=${url:-$default}
    fi
  fi
  url=${url%/}
  env_set LICENSE_PUBLIC_URL "$url"
  env_set LICENSE_SERVER_PORT "$port"
  write_license_compose "$port"
  ok "License server: $url (customers install with: bash <(curl -fsSL $url/install))"
}

setup_token() {
  local token="" origin="" rc
  token=$(env_get BOT_TOKEN)
  origin="existing .env"
  if [[ -n ${BOT_TOKEN:-} ]]; then
    token=$BOT_TOKEN
    origin="BOT_TOKEN"
  fi
  token=${token//[[:space:]]/}
  while true; do
    if [[ -z $token ]]; then
      if [[ $NONINTERACTIVE == 1 ]]; then
        die "BOT_TOKEN is required in non-interactive mode (BOT_TOKEN=123456:ABC... bash install.sh)."
      fi
      info "Create a bot with @BotFather in Telegram (/newbot) and copy its token."
      ask token "Bot token: "
      token=${token//[[:space:]]/}
      origin="input"
      if [[ -z $token ]]; then
        warn "The bot token is required."
        continue
      fi
    fi
    if ! valid_token "$token"; then
      err "Invalid bot token ($origin). A token looks like 123456789:AAH... (digits, a colon, then at least 30 letters, digits, _ or -)."
      if [[ $NONINTERACTIVE == 1 ]]; then
        exit 1
      fi
      token=""
      continue
    fi
    rc=0
    tg_get_me "$token" || rc=$?
    case $rc in
      0)
        BOT_USERNAME=$TG_USERNAME
        ok "Telegram accepted the token: @${BOT_USERNAME:-unknown}"
        break
        ;;
      1)
        err "Telegram rejected this token: $TG_ERROR"
        if [[ $NONINTERACTIVE == 1 ]]; then
          exit 1
        fi
        token=""
        ;;
      *)
        warn "Could not reach api.telegram.org to check the token ($TG_ERROR). Continuing."
        warn "The bot needs the Telegram API: the server must be outside Iran, where Telegram is blocked."
        break
        ;;
    esac
  done
  env_set BOT_TOKEN "$token"
}

setup_admins() {
  local raw ids="" origin
  raw=$(env_get ADMIN_IDS)
  origin="existing .env"
  if [[ -n ${ADMIN_IDS:-} ]]; then
    raw=$ADMIN_IDS
    origin="ADMIN_IDS"
  fi
  while true; do
    if [[ -n $raw ]]; then
      if ids=$(normalize_ids "$raw"); then
        break
      fi
      err "Invalid admin IDs ($origin): use numeric Telegram user IDs separated by commas."
      if [[ $NONINTERACTIVE == 1 ]]; then
        exit 1
      fi
    elif [[ $NONINTERACTIVE == 1 ]]; then
      die "ADMIN_IDS is required in non-interactive mode (e.g. ADMIN_IDS=123456789)."
    fi
    info "Your numeric Telegram ID is shown by @userinfobot. Separate several admins with commas."
    ask raw "Admin ID(s): "
    origin="input"
  done
  env_set ADMIN_IDS "$ids"
  ok "Admins: $ids"
}

setup_openrouter() {
  local key current
  current=$(env_get OPENROUTER_API_KEY)
  key=${OPENROUTER_API_KEY:-}
  if [[ -z $key && -n $current ]]; then
    info "Keeping the existing OpenRouter key (AI support enabled)."
    return 0
  fi
  if [[ -z $key && $NONINTERACTIVE != 1 ]]; then
    info "AI support (optional) answers users with an OpenRouter model. Get a key at https://openrouter.ai/keys"
    while true; do
      ask key "OpenRouter API key (press Enter to skip): "
      if [[ -z $key || $key =~ ^[A-Za-z0-9._:-]{16,200}$ ]]; then
        break
      fi
      warn "That does not look like an API key (e.g. sk-or-v1-...). Try again or press Enter to skip."
    done
  fi
  if [[ -z $key ]]; then
    info "AI support stays off for now; enable it later with: SpeediT -> Settings -> Change AI key."
    return 0
  fi
  if [[ ! $key =~ ^[A-Za-z0-9._:-]{16,200}$ ]]; then
    die "OPENROUTER_API_KEY has an invalid format."
  fi
  env_set OPENROUTER_API_KEY "$key"
  ok "OpenRouter key saved (AI support enabled)."
}

pg_volume_exists() {
  docker volume inspect speedvipbot_pgdata >/dev/null 2>&1 </dev/null
}

setup_secrets() {
  local value
  value=$(env_get POSTGRES_PASSWORD)
  if [[ -z $value || $value == change-me ]]; then
    if [[ $value == change-me ]] && pg_volume_exists; then
      warn "Keeping POSTGRES_PASSWORD: the existing database was created with it."
    else
      env_set POSTGRES_PASSWORD "$(openssl rand -hex 24)"
      ok "Generated a random PostgreSQL password."
    fi
  else
    info "Keeping the existing PostgreSQL password."
  fi
  value=$(env_get REDIS_PASSWORD)
  if [[ -z $value || $value == change-me ]]; then
    env_set REDIS_PASSWORD "$(openssl rand -hex 24)"
    ok "Generated a random Redis password."
  else
    info "Keeping the existing Redis password."
  fi
  value=$(env_get SECRET_KEY)
  if [[ -z $value ]]; then
    value=$(openssl rand 32 | base64 | tr '+/' '-_')
    if ! valid_fernet "$value"; then
      die "Could not generate SECRET_KEY with openssl."
    fi
    env_set SECRET_KEY "$value"
    ok "Generated the encryption key (SECRET_KEY)."
  else
    if ! valid_fernet "$value"; then
      warn "SECRET_KEY in .env does not look like a Fernet key; it was NOT changed (stored secrets depend on it)."
    fi
    info "Keeping the existing SECRET_KEY."
  fi
}

configure_env() {
  local line key
  step "Configuring the bot ($ENV_FILE)"
  if [[ ! -f $ENV_FILE ]]; then
    cp -- "$INSTALL_DIR/.env.example" "$ENV_FILE"
    chmod 600 -- "$ENV_FILE"
    ok "Created .env from .env.example."
  else
    chmod 600 -- "$ENV_FILE"
    cp -p -- "$ENV_FILE" "$ENV_FILE.bak"
    info "Updating the existing .env (backup: .env.bak); existing secrets are kept."
    # Add settings that newer versions introduced, with their default values.
    while IFS= read -r line || [[ -n $line ]]; do
      line=${line%$'\r'}
      if [[ $line =~ ^([A-Z][A-Z0-9_]*)= ]]; then
        key=${BASH_REMATCH[1]}
        if ! env_has "$key"; then
          printf '%s\n' "$line" >>"$ENV_FILE"
          info "Added the new setting $key."
        fi
      fi
    done <"$INSTALL_DIR/.env.example"
  fi
  setup_token
  if [[ $MODE == package ]]; then
    check_license_for_bot "$(env_get BOT_TOKEN)"
    env_set LICENSE_CODE "$LICENSE_CODE"
    env_set LICENSE_SERVER "$LICENSE_SERVER"
    if [[ -n $VENDOR_BOT ]]; then
      env_set LICENSE_VENDOR_BOT "$VENDOR_BOT"
    fi
  fi
  setup_admins
  setup_openrouter
  setup_secrets
  if [[ $MODE == git ]]; then
    setup_seller
  fi
  chmod 600 -- "$ENV_FILE"
  ok "Settings saved in $ENV_FILE (mode 600)."
  # Backups (made in the bot, by the worker or with SpeediT) live here; the containers see it as
  # /app/backups and run as uid 1000.
  mkdir -p -- "$INSTALL_DIR/backups"
  chmod 750 -- "$INSTALL_DIR/backups"
  if [[ $EUID -eq 0 ]]; then
    chown 1000:1000 -- "$INSTALL_DIR/backups" 2>/dev/null || true
  fi
  ok "Backups directory: $INSTALL_DIR/backups"
  # Requests of the in-bot updater to `SpeediT agent` (see scripts/SpeediT) and its answers.
  mkdir -p -- "$INSTALL_DIR/control"
  chmod 750 -- "$INSTALL_DIR/control"
  if [[ $EUID -eq 0 ]]; then
    chown 1000:1000 -- "$INSTALL_DIR/control" 2>/dev/null || true
  fi
}

install_cli() {
  step "Installing the SpeediT command"
  if [[ ! -f $INSTALL_DIR/scripts/SpeediT ]]; then
    die "scripts/SpeediT is missing from the downloaded code."
  fi
  chmod +x -- "$INSTALL_DIR/scripts/SpeediT"
  mkdir -p -- "$BIN_DIR"
  ln -sfn -- "$INSTALL_DIR/scripts/SpeediT" "$BIN_DIR/SpeediT"
  rm -f -- "$BIN_DIR/kara"
  # The command used to be called `vipbot`. Keep it working as an alias so the
  # scripts and habits of an existing install do not break.
  ln -sfn -- "$INSTALL_DIR/scripts/SpeediT" "$BIN_DIR/vipbot"
  ln -sfn -- "$INSTALL_DIR/scripts/SpeediT" "$BIN_DIR/speediT"
  ok "Installed $BIN_DIR/SpeediT"
  if [[ ${VIPBOT_SKIP_AGENT:-0} != 1 ]]; then
    if VIPBOT_DIR="$INSTALL_DIR" VIPBOT_BIN_DIR="$BIN_DIR" bash "$INSTALL_DIR/scripts/SpeediT" agent setup >/dev/null 2>&1 </dev/null; then
      ok "Installed the updater agent (in-bot updates from the admin panel)."
    else
      warn "Could not install the updater agent; in-bot updates need: SpeediT agent setup"
    fi
  fi
}

compose() {
  local files=(-f "$INSTALL_DIR/docker-compose.yml")
  [[ -f $INSTALL_DIR/docker-compose.license.yml ]] && files+=(-f "$INSTALL_DIR/docker-compose.license.yml")
  [[ -f $INSTALL_DIR/docker-compose.override.yml ]] && files+=(-f "$INSTALL_DIR/docker-compose.override.yml")
  docker compose --project-directory "$INSTALL_DIR" "${files[@]}" "$@"
}

show_failure_logs() {
  warn "Last log lines of the migrations and the bot:"
  compose logs --no-color --tail=60 migrate bot </dev/null 2>&1 || true
  info ""
  info "Common causes: a wrong bot token (SpeediT -> Settings), no access to the Telegram API (the"
  info "server must be outside Iran), or Docker Hub being blocked (see the README, 'Troubleshooting')."
  info "After fixing the cause, run the installer again or: SpeediT restart"
}

wait_for_bot() {
  local interval=${VIPBOT_WAIT_INTERVAL:-3} i id state status restarts migrate stable=0
  migrate=$(compose ps -a --format '{{.Service}} {{.State}} {{.ExitCode}}' </dev/null 2>/dev/null |
    awk '$1 == "migrate" { print $2, $3 }') || migrate=""
  if [[ -n $migrate && $migrate != "exited 0" ]]; then
    err "The database migration did not finish successfully ($migrate)."
    return 1
  fi
  ok "Database migrations completed."
  info "Waiting for the bot to start ..."
  for ((i = 0; i < 20; i++)); do
    id=$(compose ps -q bot </dev/null 2>/dev/null) || id=""
    state=""
    if [[ -n $id ]]; then
      state=$(docker inspect -f '{{.State.Status}} {{.RestartCount}}' "${id%%$'\n'*}" </dev/null 2>/dev/null) || state=""
    fi
    status=${state%% *}
    restarts=${state##* }
    if [[ $status == running && $restarts == 0 ]]; then
      stable=$((stable + 1))
      if ((stable >= 4)); then
        return 0
      fi
    elif [[ -n $state && ($restarts != 0 || $status == exited || $status == dead) ]]; then
      err "The bot container stopped or restarted ($state)."
      return 1
    fi
    sleep "$interval"
  done
  err "The bot did not reach a stable running state in time."
  return 1
}

start_stack() {
  step "Building and starting SpeedVipBot"
  if [[ ${VIPBOT_SKIP_START:-0} == 1 ]]; then
    info "Skipping the start (VIPBOT_SKIP_START=1). Start it later with: SpeediT restart"
    return 0
  fi
  info "The first build downloads and builds the images; this can take a few minutes ..."
  if ! compose up -d --build </dev/null; then
    err "Starting the containers failed."
    show_failure_logs
    exit 1
  fi
  if ! wait_for_bot; then
    show_failure_logs
    exit 1
  fi
  STARTED=1
  ok "SpeedVipBot is running."
}

license_note() {
  if [[ $MODE == package ]]; then
    printf '\n    The license code was entered during the installation; the bot activates it at start.'
  elif [[ -n $(env_get LICENSE_SIGNING_KEY) ]]; then
    printf '\n    Seller bot: the admin panel has the creator panel. Customers install with:\n    bash <(curl -fsSL %s/install)' "$(env_get LICENSE_PUBLIC_URL)"
  else
    printf '\n    The bot asks for its license code (SVL-...) in Telegram.'
  fi
}

summary() {
  local link=""
  if [[ -n $BOT_USERNAME ]]; then
    link="https://t.me/$BOT_USERNAME"
  fi
  printf '\n%s================================================%s\n' "$C_GREEN" "$C_RESET"
  printf '%s SpeedVipBot is installed%s\n' "$C_BOLD" "$C_RESET"
  printf '%s================================================%s\n' "$C_GREEN" "$C_RESET"
  if [[ -n $BOT_USERNAME ]]; then
    info " Bot:        @$BOT_USERNAME  ($link)"
  fi
  info " Directory:  $INSTALL_DIR"
  info " Settings:   $ENV_FILE  (mode 600; keep it private)"
  if [[ $STARTED == 1 ]]; then
    info " Status:     running"
  else
    info " Status:     not started (start it with: SpeediT restart)"
  fi
  cat <<EOF

Next steps:
 1. Open ${link:-your bot} in Telegram and send /start.$(license_note)
 2. Open the admin panel from the main menu (the admin button is shown to the
    admin IDs only) or send /admin.
 3. Set up the shop step by step: VPN panels -> categories -> plans ->
    payment cards / gateways -> support group -> force-join channels -> emojis.

Server control panel (English menu):
 SpeediT               status, backup & restore, update, live logs, settings, uninstall
 SpeediT status           quick health report
 SpeediT backup send      create a backup and send it to Telegram
 SpeediT import <file>    add a backup file (path on this server or https:// URL)
 SpeediT update           update to the latest version (with automatic rollback)
 SpeediT logs bot         follow the bot logs (Ctrl+C to stop)

Note: the server must be outside Iran, because the Telegram API is blocked there.
EOF
}

main() {
  parse_args "$@"
  printf '%sSpeedVipBot installer%s\n' "$C_BOLD" "$C_RESET"
  check_root
  open_tty
  check_os
  install_packages
  install_docker
  check_docker_hub
  if [[ $MODE == package ]]; then
    setup_license
    fetch_package
  else
    fetch_code
  fi
  configure_env
  install_cli
  start_stack
  summary
}

main "$@"
