#!/bin/sh
# ---------------------------------------------------------------------------
# Web container entrypoint.
#
# TLS_MODE picks how this container is fronted:
#
#   proxied     (default) — TLS terminates upstream: DSM's reverse proxy with
#                its Let's Encrypt certificate, or a Cloudflare Tunnel. This
#                container serves plain HTTP on 80 and issues NO redirect.
#                The redirect is omitted on purpose: upstream terminates TLS
#                and forwards over HTTP, so redirecting to HTTPS here bounces
#                the browser back to the front door, which forwards as HTTP
#                again — an infinite loop. The front door owns the redirect.
#
#   selfsigned  — this container terminates TLS itself using a locally
#                generated CA. Right for a LAN-only deployment with no domain.
#                Means a trust-store install on every device.
#
# For an internet-reachable site with a real domain, use "proxied" and let
# DSM or Cloudflare hold a publicly trusted certificate. Self-signed on a
# public site trains visitors to click through security warnings, which is a
# bad thing to teach anyone.
# ---------------------------------------------------------------------------
set -eu

TLS_MODE="${TLS_MODE:-proxied}"
CERT_DIR="${CERT_DIR:-/certs}"
DAYS="${TLS_DAYS:-3650}"
CA_DAYS="${TLS_CA_DAYS:-3650}"
HOSTNAMES="${TLS_HOSTNAMES:-localhost synology.local}"
IPS="${TLS_IPS:-127.0.0.1}"

# Use the nginx templates and csp-hashes.sh that sit beside this script when
# they are there (the compose file runs it from the mounted ./web folder), and
# the copies inside the image otherwise. That keeps all three in step.
HERE=$(dirname "$0")
if [ -d "$HERE/templates" ]; then
  TEMPLATE_DIR="$HERE/templates"
else
  TEMPLATE_DIR=/etc/nginx/templates
fi

log() { echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') [web] $*"; }

mkdir -p /var/cache/nginx/api

case "$TLS_MODE" in
  proxied)
    log "TLS_MODE=proxied — serving HTTP on 80, TLS terminates upstream"
    cp "$TEMPLATE_DIR/proxied.conf" /etc/nginx/conf.d/default.conf
    ;;
  selfsigned)
    log "TLS_MODE=selfsigned — terminating TLS in this container"
    cp "$TEMPLATE_DIR/selfsigned.conf" /etc/nginx/conf.d/default.conf
    mkdir -p "$CERT_DIR"
    if [ -f "$CERT_DIR/server.crt" ] && [ -f "$CERT_DIR/server.key" ]; then
      log "certificate already present, leaving it alone"
      exp=$(openssl x509 -in "$CERT_DIR/server.crt" -noout -enddate 2>/dev/null | cut -d= -f2 || echo unknown)
      log "expires: $exp"
    else
      log "generating local CA and server certificate"
      san=""
      for h in $HOSTNAMES; do san="${san}DNS:${h},"; done
      for i in $IPS;       do san="${san}IP:${i},";  done
      san=$(echo "$san" | sed 's/,$//')
      log "SANs: $san"

      openssl req -x509 -newkey rsa:4096 -sha256 -days "$CA_DAYS" -nodes \
        -keyout "$CERT_DIR/ca.key" -out "$CERT_DIR/ca.crt" \
        -subj "/CN=European Data Project local CA/O=European Data Project" \
        -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
        -addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null

      openssl req -newkey rsa:2048 -sha256 -nodes \
        -keyout "$CERT_DIR/server.key" -out "$CERT_DIR/server.csr" \
        -subj "/CN=${HOSTNAMES%% *}/O=European Data Project" 2>/dev/null

      cat > "$CERT_DIR/server.ext" <<EOF
basicConstraints=CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=$san
EOF
      openssl x509 -req -in "$CERT_DIR/server.csr" -CA "$CERT_DIR/ca.crt" \
        -CAkey "$CERT_DIR/ca.key" -CAcreateserial -sha256 -days "$DAYS" \
        -extfile "$CERT_DIR/server.ext" -out "$CERT_DIR/server.crt" 2>/dev/null

      rm -f "$CERT_DIR/server.csr" "$CERT_DIR/server.ext"
      chmod 600 "$CERT_DIR/ca.key" "$CERT_DIR/server.key"
      chmod 644 "$CERT_DIR/ca.crt" "$CERT_DIR/server.crt"
      log "done. Trust $CERT_DIR/ca.crt on your devices to remove warnings."
    fi
    ;;
  *)
    log "ERROR: TLS_MODE must be 'proxied' or 'selfsigned', got '$TLS_MODE'"
    exit 1
    ;;
esac

# ---------------------------------------------------------------------------
# Site URL substitution, robots.txt and sitemap.xml.
#
# Canonical, Open Graph and JSON-LD tags need ABSOLUTE urls — crawlers and
# link scrapers resolve them without page context, so a relative path is
# useless there. The domain isn't known at image build time, so index.html
# ships with a __SITE_URL__ placeholder that is filled in here from SITE_URL.
#
# Rendered from a pristine template on every start rather than edited in
# place, so restarting never double-substitutes or leaves a half-written file.
# ---------------------------------------------------------------------------
SITE_URL="${SITE_URL:-}"
# Generated files land on a tmpfs, not in the image. That is what lets the
# container run with read_only: true — and it also means the static assets can
# be bind-mounted read-only from the host for live editing.
HTML_DIR=/run/generated
STATIC_DIR=/srv/static
mkdir -p "$HTML_DIR"

if [ -z "$SITE_URL" ]; then
  log "WARNING: SITE_URL is not set. Canonical, Open Graph and structured-data"
  log "         tags need an absolute URL — without one, shared links will not"
  log "         render a preview card and search engines cannot resolve the"
  log "         canonical. Set SITE_URL=https://yourdomain.org in .env."
  SITE_URL=""
fi
# Trailing slashes would produce '//og-image.png' in the generated tags.
SITE_URL=$(echo "$SITE_URL" | sed 's|/*$||')

GA_ID="${GA_MEASUREMENT_ID:-}"
sed -e "s|__SITE_URL__|${SITE_URL}|g" -e "s|__GA_ID__|${GA_ID}|g" \
    "$STATIC_DIR/index.html" > "$HTML_DIR/index.html"

# Replace 'unsafe-inline' in script-src with hashes of the actual inline
# blocks. Computed from the rendered file rather than baked in, because the
# GA id is substituted at startup and index.html is bind-mounted for live
# editing — a precomputed hash would go stale silently.
#
# If extraction ever returns nothing, keep 'unsafe-inline' rather than
# shipping a policy that blocks the site's own scripts. A weaker policy is
# recoverable; a blank dashboard on a NAS you are not sitting next to is not.
HASHES=$(sh "$HERE/csp-hashes.sh" "$HTML_DIR/index.html" 2>/dev/null || true)
if [ -n "$HASHES" ]; then
  log "CSP: hashing $(echo "$HASHES" | tr ' ' '\n' | grep -c sha256) inline script block(s)"
  sed -i "s|script-src 'self' 'unsafe-inline'|script-src 'self' ${HASHES}|" \
    /etc/nginx/conf.d/default.conf
else
  log "CSP: could not hash inline scripts — leaving 'unsafe-inline' in place"
fi

# Widen the Content-Security-Policy for Google Analytics ONLY when a
# measurement ID is set. Leaving googletagmanager.com permanently allowed
# would weaken the policy for everyone, including deployments that never turn
# analytics on.
if [ -n "$GA_ID" ]; then
  log "analytics configured ($GA_ID) — widening CSP for Google Tag Manager"
  sed -i \
    -e "s|https://cdnjs.cloudflare.com|https://cdnjs.cloudflare.com https://www.googletagmanager.com|" \
    -e "s|img-src 'self' data:|img-src 'self' data: https://*.google-analytics.com https://*.googletagmanager.com|" \
    -e "s|connect-src 'self'|connect-src 'self' https://*.google-analytics.com https://*.analytics.google.com https://*.googletagmanager.com|" \
    /etc/nginx/conf.d/default.conf
else
  log "no GA_MEASUREMENT_ID — analytics disabled, CSP left strict"
fi
log "rendered index.html with SITE_URL='${SITE_URL:-(unset)}'"

# robots.txt. AI crawler handling is a deliberate choice, not a default:
# this project publishes structured Dataset metadata precisely so it gets
# found, and blocking indiscriminately works against that. Set
# BLOCK_AI_CRAWLERS=true in .env to opt out of AI training crawlers while
# keeping search engines.
#
# WHEN THIS STOPS BEING A PREFERENCE: if you enable ACLED, its data is
# CC BY-NC. Bulk ingestion into commercial AI training sits badly with a
# non-commercial licence, and you are the one republishing it — at that point
# switching this on is a licensing matter, not a taste one.
#
# Note this only works on crawlers that honour robots.txt. Badly-behaved
# scrapers ignore it entirely; rate limiting and a CDN are what stop those.
{
  echo "User-agent: *"
  echo "Allow: /"
  echo ""
  echo "# The API returns the same data the page shows, but crawling it triggers"
  echo "# figure renders that are useless to index and expensive to generate."
  echo "Disallow: /api/"
  echo ""

  if [ "${BLOCK_AI_CRAWLERS:-false}" = "true" ]; then
    echo "# AI training crawlers are disallowed. Search engines are not."
    for ua in GPTBot ChatGPT-User OAI-SearchBot ClaudeBot Claude-Web anthropic-ai \
              CCBot PerplexityBot Bytespider Google-Extended Applebot-Extended \
              FacebookBot Meta-ExternalAgent Diffbot Omgilibot ImagesiftBot; do
      echo "User-agent: $ua"
      echo "Disallow: /"
      echo ""
    done
  fi

  echo "Sitemap: ${SITE_URL}/sitemap.xml"
  # Static, written by tools/build_seo.py.
  [ -s "$STATIC_DIR/sitemap-topics.xml" ] && echo "Sitemap: ${SITE_URL}/sitemap-topics.xml"
  true
} > "$HTML_DIR/robots.txt"
log "robots.txt written (BLOCK_AI_CRAWLERS=${BLOCK_AI_CRAWLERS:-false})"

# One URL. The tab router is hash-based (/#accession), and search engines
# ignore fragments, so listing per-tab URLs here would list URLs that do not
# exist as distinct pages. The topic pages (/energy/ and so on) are real, and
# are listed in sitemap-topics.xml.
cat > "$HTML_DIR/sitemap.xml" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>${SITE_URL}/</loc>
    <lastmod>$(date -u '+%Y-%m-%d')</lastmod>
    <changefreq>hourly</changefreq>
    <priority>1.0</priority>
  </url>
</urlset>
EOF
log "generated robots.txt and sitemap.xml"

log "starting nginx"
exec nginx -g 'daemon off;'
