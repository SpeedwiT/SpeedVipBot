#!/bin/bash
# Exercise the certificate helpers from scripts/vipbot against a real local TLS server.
set -u
pass=0; fail=0
check() { if [[ $2 == "$3" ]]; then echo "ok   $1"; pass=$((pass+1)); else echo "FAIL $1: got [$2] want [$3]"; fail=$((fail+1)); fi; }

# Pull in just the helpers (the script's top-level code needs a real install).
tmp=$(mktemp -d)
sed -n '/^# web_public_ip --/,/^# web_cert_report DOMAIN/p' scripts/vipbot > "$tmp/helpers.sh"
sed -n '/^web_cert_report()/,/^}/p' scripts/vipbot >> "$tmp/helpers.sh"
env_get() { printf '%s\n' "${2:-}"; }   # stubs for what the helpers read
web_compose() { printf '%s\n' "$FAKE_CADDY_LOG"; }
port_in_use() { return 1; }
err() { printf 'ERR %s\n' "$*"; }; warn() { printf 'WARN %s\n' "$*"; }
info() { printf 'INFO %s\n' "$*"; }; ok() { printf 'OK %s\n' "$*"; }
FAKE_CADDY_LOG=""
# shellcheck disable=SC1090
source "$tmp/helpers.sh"

# ---- a real certificate, served locally on 8443 with openssl -------------------------------
openssl req -x509 -newkey rsa:2048 -nodes -keyout "$tmp/k.pem" -out "$tmp/c.pem" -days 2 \
  -subj "/CN=shop.example.ir" -addext "subjectAltName=DNS:shop.example.ir" >/dev/null 2>&1
openssl s_server -quiet -accept 8443 -cert "$tmp/c.pem" -key "$tmp/k.pem" -naccept 20 >/dev/null 2>&1 &
server=$!
sleep 1
env_get() { case $1 in HTTPS_PORT) printf '8443\n' ;; *) printf '%s\n' "${2:-}" ;; esac; }
state=$(web_cert_state shop.example.ir)
check "a real certificate reads as ok" "${state%%|*}" "ok"
echo "     -> $state"
kill $server 2>/dev/null; wait $server 2>/dev/null

# ---- a real cert for ANOTHER domain (e.g. an x-ui panel already on :443) must read as foreign ----
openssl req -x509 -newkey rsa:2048 -nodes -keyout "$tmp/kf.pem" -out "$tmp/cf.pem" -days 2 \
  -subj "/CN=panel.other.com" -addext "subjectAltName=DNS:panel.other.com" >/dev/null 2>&1
openssl s_server -quiet -accept 8443 -cert "$tmp/cf.pem" -key "$tmp/kf.pem" -naccept 20 >/dev/null 2>&1 &
server=$!
sleep 1
state=$(web_cert_state shop.example.ir)
check "a cert for a different domain reads as foreign" "${state%%|*}" "foreign"
line=$(web_cert_report shop.example.ir)
case $line in cert=foreign\ *) echo "ok   the foreign report line is well formed"; pass=$((pass+1)) ;;
  *) echo "FAIL the foreign report line is well formed: got [$line]"; fail=$((fail+1)) ;; esac
kill $server 2>/dev/null; wait $server 2>/dev/null

# ---- Caddy's own internal certificate must never count as working --------------------------
openssl req -x509 -newkey rsa:2048 -nodes -keyout "$tmp/k2.pem" -out "$tmp/c2.pem" -days 2 \
  -subj "/CN=Caddy Local Authority - ECC Intermediate" >/dev/null 2>&1
openssl s_server -quiet -accept 8443 -cert "$tmp/c2.pem" -key "$tmp/k2.pem" -naccept 20 >/dev/null 2>&1 &
server=$!
sleep 1
state=$(web_cert_state shop.example.ir)
check "Caddy's internal certificate reads as internal" "${state%%|*}" "internal"
kill $server 2>/dev/null; wait $server 2>/dev/null

# ---- nothing listening -----------------------------------------------------------------------
sleep 1
state=$(web_cert_state shop.example.ir)
check "no server at all reads as none" "${state%%|*}" "none"

# ---- the ACME failure is pulled out of Caddy's log -------------------------------------------
FAKE_CADDY_LOG='{"level":"info","msg":"serving initial configuration"}
{"level":"error","msg":"could not get certificate from issuer: HTTP 403 urn:ietf:params:acme:error:unauthorized"}
{"level":"info","msg":"waiting"}'
reason=$(web_cert_error)
case $reason in *"urn:ietf:params:acme:error:unauthorized"*) echo "ok   the ACME error is extracted"; pass=$((pass+1)) ;;
  *) echo "FAIL the ACME error is extracted: got [$reason]"; fail=$((fail+1)) ;; esac

FAKE_CADDY_LOG='{"level":"info","msg":"certificate obtained successfully"}'
reason=$(web_cert_error)
check "a clean log yields no error" "$reason" ""

# ---- the one-line report the bot parses ------------------------------------------------------
openssl s_server -quiet -accept 8443 -cert "$tmp/c.pem" -key "$tmp/k.pem" -naccept 20 >/dev/null 2>&1 &
server=$!
sleep 1
line=$(web_cert_report shop.example.ir)
case $line in cert=ok\ issuer=*\ until=*) echo "ok   the report line is well formed"; pass=$((pass+1)) ;;
  *) echo "FAIL the report line is well formed: got [$line]"; fail=$((fail+1)) ;; esac
echo "     -> $line"
kill $server 2>/dev/null; wait $server 2>/dev/null

rm -rf "$tmp"
echo "---- $pass passed, $fail failed"
[[ $fail -eq 0 ]]
