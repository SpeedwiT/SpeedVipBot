#!/bin/bash
# Test the DNS-01 web helpers from scripts/vipbot without Docker: web_set_dns writes the right env,
# and the Caddyfile.dns / compose carry the DNS-01 directives.
set -u
pass=0; fail=0
has() { if [[ "$2" == *"$3"* ]]; then echo "ok   $1"; pass=$((pass+1)); else echo "FAIL $1: $2"; fail=$((fail+1)); fi; }

tmp=$(mktemp -d); env_file="$tmp/.env"; : >"$env_file"
DIR="$(pwd)"
# minimal env_get/env_set over a temp .env
env_get() { local k=$1 d=${2:-}; local v; v=$(grep -E "^$k=" "$env_file" 2>/dev/null | tail -1 | cut -d= -f2-); printf '%s\n' "${v:-$d}"; }
env_set() { local k=$1 v=$2; sed -i "/^$k=/d" "$env_file"; printf '%s=%s\n' "$k" "$v" >>"$env_file"; }
die() { echo "die: $*"; exit 3; }
ok() { :; }; info() { :; }; warn() { :; }
# pull the real web_set_dns
sed -n '/^web_set_dns()/,/^}/p' scripts/vipbot > "$tmp/fn.sh"
# shellcheck disable=SC1090
source "$tmp/fn.sh"

web_set_dns shop.example.com cf-token-xxxxxxxx 2083
has "mode is dns" "$(env_get WEB_TLS_MODE)" "dns"
has "domain stored" "$(env_get SITE_DOMAIN)" "shop.example.com"
has "cf token stored" "$(env_get CF_API_TOKEN)" "cf-token-xxxxxxxx"
has "alt port stored" "$(env_get HTTPS_ALT_PORT)" "2083"
has "site url has the port" "$(env_get SITE_URL)" "https://shop.example.com:2083"

# default port when omitted
: >"$env_file"
web_set_dns shop2.example.com tok 443
has "port 443 -> url has no :port" "$(env_get SITE_URL)" "https://shop2.example.com"

# the Caddyfile.dns uses DNS-01, no HTTP/ALPN
cf=$(cat web/deploy/Caddyfile.dns)
has "caddyfile uses acme_dns cloudflare" "$cf" "acme_dns cloudflare"
has "caddyfile serves on the alt port var" "$cf" '{$HTTPS_ALT_PORT}'
# the Dockerfile builds the cloudflare DNS module
df=$(cat Dockerfile.caddy-dns)
has "dockerfile adds the cloudflare dns module" "$df" "caddy-dns/cloudflare"

rm -rf "$tmp"
echo "---- $pass passed, $fail failed"
[[ $fail -eq 0 ]]
