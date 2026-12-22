#!/bin/sh
# ---------------------------------------------------------------------------
# Pre-deployment check. Run this on the NAS before the first
# `docker compose up`, from the project directory:
#
#     sh preflight.sh
#
# It reads .env and checks the things that fail SILENTLY once running —
# a backup folder the container can't write to, a port already taken by
# another container, a SITE_URL that would break the share cards.
# ---------------------------------------------------------------------------
ok=0; warn=0; fail=0
say()  { printf '  %s\n' "$1"; }
pass() { printf '  \033[32mOK\033[0m    %s\n' "$1"; ok=$((ok+1)); }
warned(){ printf '  \033[33mWARN\033[0m  %s\n' "$1"; warn=$((warn+1)); }
bad()  { printf '  \033[31mFAIL\033[0m  %s\n' "$1"; fail=$((fail+1)); }

echo "European Data Project — preflight"
echo

if [ ! -f .env ]; then
  bad ".env is missing. Copy .env.example to .env and edit it."
  echo; echo "Stopping here: nothing else can be checked without it."; exit 1
fi
# shellcheck disable=SC1091
. ./.env 2>/dev/null || true
pass ".env found"

# --- the one that fails silently ------------------------------------------
BP="${BACKUP_PATH:-./backups}"
if [ ! -d "$BP" ]; then
  warned "backup folder $BP does not exist yet — compose will create it, but see the ACL note below"
else
  if ( : > "$BP/.edp-write-test" ) 2>/dev/null; then
    rm -f "$BP/.edp-write-test"
    pass "backup folder $BP is writable"
  else
    bad "backup folder $BP is NOT writable."
    say "      In File Station: right-click the folder, Properties, Permission,"
    say "      add Everyone: Read & Write, apply to sub-folders and files."
    say "      Without this pg_dump fails every night and logs it quietly."
  fi
fi

# --- ports -----------------------------------------------------------------
check_port() {
  p="$1"; label="$2"
  if command -v nc >/dev/null 2>&1 && nc -z 127.0.0.1 "$p" 2>/dev/null; then
    bad "port $p ($label) is already in use — change it in .env"
  elif netstat -ltn 2>/dev/null | grep -q ":$p "; then
    bad "port $p ($label) is already in use — change it in .env"
  else
    pass "port $p ($label) is free"
  fi
}
check_port "${WEB_PORT:-8080}" "WEB_PORT"

# With a tunnel the host port should not be reachable from the LAN at all.
if [ -n "${CLOUDFLARE_TUNNEL_TOKEN:-}" ]; then
  if [ "${WEB_BIND:-0.0.0.0}" = "127.0.0.1" ]; then
    pass "tunnel configured and WEB_BIND is loopback-only"
  else
    warned "tunnel token is set but WEB_BIND=${WEB_BIND:-0.0.0.0}"
    say "      cloudflared reaches the container over the Docker network, so"
    say "      the host port is not needed. Set WEB_BIND=127.0.0.1 to stop"
    say "      the dashboard being reachable from the LAN as well."
  fi
fi
[ "${TLS_MODE:-proxied}" = "selfsigned" ] && check_port "${WEB_TLS_PORT:-8443}" "WEB_TLS_PORT"

# --- secrets ---------------------------------------------------------------
case "${POSTGRES_PASSWORD:-}" in
  ""|change-me) bad "POSTGRES_PASSWORD is unset or still 'change-me'" ;;
  *) [ "${#POSTGRES_PASSWORD}" -lt 12 ] \
       && warned "POSTGRES_PASSWORD is under 12 characters" \
       || pass "POSTGRES_PASSWORD is set" ;;
esac

# --- public URL ------------------------------------------------------------
case "${SITE_URL:-}" in
  "") warned "SITE_URL is blank — shared links will not render a preview card" ;;
  https://*) case "$SITE_URL" in
               */) warned "SITE_URL has a trailing slash; it will be stripped" ;;
               *.synology.me)
                 pass "SITE_URL is a Synology DDNS hostname: $SITE_URL"
                 say "      If your existing certificate is a *.synology.me wildcard this"
                 say "      needs no new certificate — just the reverse proxy rule." ;;
               *)  pass "SITE_URL looks right: $SITE_URL" ;;
             esac ;;
  http://*) warned "SITE_URL is http:// — should be https:// for a public site" ;;
  *) bad "SITE_URL must start with http:// or https://" ;;
esac

# --- analytics -------------------------------------------------------------
case "${GA_MEASUREMENT_ID:-}" in
  "") say "  ----  analytics off (GA_MEASUREMENT_ID blank)" ;;
  G-*) pass "GA measurement ID set: $GA_MEASUREMENT_ID" ;;
  *) bad "GA_MEASUREMENT_ID should look like G-XXXXXXXXXX" ;;
esac

# --- optional sources ------------------------------------------------------
[ -n "${AGSI_API_KEY:-}" ] && pass "AGSI key set (gas storage will populate)" \
                           || say "  ----  no AGSI key: the Energy tab stays empty"
[ -n "${ALERTS_IN_UA_TOKEN:-}" ] && pass "alerts.in.ua token set" \
                                 || say "  ----  no alerts.in.ua token: air raid panel stays empty"

# --- seeded data -----------------------------------------------------------
for f in fetcher/data/hrmmu_civilian_casualties.csv fetcher/data/accession_chapters.csv; do
  [ -f "$f" ] && pass "seed data present: $f" || bad "missing seed data: $f"
done

# --- compose ---------------------------------------------------------------
if command -v docker >/dev/null 2>&1; then
  if docker compose config >/dev/null 2>&1; then
    pass "docker compose config parses"
  else
    bad "docker compose config failed — run 'docker compose config' to see why"
  fi
fi

echo
printf '  %d passed, %d warnings, %d failures\n' "$ok" "$warn" "$fail"
echo
[ "$fail" -gt 0 ] && { echo "  Fix the failures before starting."; exit 1; }
echo "  Ready. Start with: docker compose up -d --build"
exit 0
