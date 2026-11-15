#!/bin/bash
# Drive the REAL managed_proxy_render + managed_web_alias from scripts/vipbot over fake mappings,
# so the per-tenant routing config is tested without Docker (and cannot drift from the script).
set -u
pass=0; fail=0
has() { if [[ "$2" == *"$3"* ]]; then echo "ok   $1"; pass=$((pass+1)); else echo "FAIL $1"; echo "$2"; fail=$((fail+1)); fi; }
hasnt() { if [[ "$2" != *"$3"* ]]; then echo "ok   $1"; pass=$((pass+1)); else echo "FAIL $1"; fail=$((fail+1)); fi; }

tmp=$(mktemp -d)
# Pull the two real functions out of the script.
sed -n '/^managed_web_alias()/,/^}/p' scripts/vipbot > "$tmp/fns.sh"
sed -n '/^managed_proxy_render()/,/^}/p' scripts/vipbot >> "$tmp/fns.sh"
env_get() { case $1 in ACME_EMAIL) printf 'seller@example.com\n' ;; *) printf '%s\n' "${2:-}" ;; esac; }
MANAGED_PROXY_DIR="$tmp/proxy"; mkdir -p "$MANAGED_PROXY_DIR/sites"
# shellcheck disable=SC1090
source "$tmp/fns.sh"

printf 'shop1.example.ir\n' >"$MANAGED_PROXY_DIR/sites/mbaaa111.domain"
managed_proxy_render; cf=$(cat "$MANAGED_PROXY_DIR/Caddyfile")
has "global ACME email" "$cf" "email seller@example.com"
has "tenant 1 block" "$cf" "shop1.example.ir {"
has "tenant 1 routed to its own container" "$cf" "reverse_proxy web-mbaaa111:8080"

printf 'shop2.example.com\n' >"$MANAGED_PROXY_DIR/sites/mbbbb222.domain"
managed_proxy_render; cf=$(cat "$MANAGED_PROXY_DIR/Caddyfile")
has "two tenants, first kept" "$cf" "shop1.example.ir {"
has "two tenants, second routed to its own container" "$cf" "reverse_proxy web-mbbbb222:8080"

printf 'bad domain!!\n' >"$MANAGED_PROXY_DIR/sites/mbccc333.domain"
managed_proxy_render; cf=$(cat "$MANAGED_PROXY_DIR/Caddyfile")
hasnt "a malformed mapping is skipped" "$cf" "mbccc333"

rm -f "$MANAGED_PROXY_DIR/sites/mbaaa111.domain"
managed_proxy_render; cf=$(cat "$MANAGED_PROXY_DIR/Caddyfile")
hasnt "a removed tenant's block is dropped" "$cf" "shop1.example.ir"
has "the remaining tenant survives" "$cf" "shop2.example.com {"

rm -rf "$tmp"
echo "---- $pass passed, $fail failed"
[[ $fail -eq 0 ]]
