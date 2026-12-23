FROM nginx:1.27-alpine

# openssl is only needed for TLS_MODE=selfsigned; the base image omits it.
RUN apk add --no-cache openssl

COPY templates/ /etc/nginx/templates/
COPY tls-entrypoint.sh /usr/local/bin/tls-entrypoint.sh
COPY csp-hashes.sh /usr/local/bin/csp-hashes.sh
RUN chmod +x /usr/local/bin/tls-entrypoint.sh /usr/local/bin/csp-hashes.sh

# Baked in as a fallback so the image runs standalone. In the compose file
# ./web is bind-mounted over this path, which is what makes edits to
# style.css, app.js or the flags take effect on refresh instead of needing a
# rebuild. index.html here is the TEMPLATE — the entrypoint renders it with
# SITE_URL substituted into /run/generated/index.html.
COPY index.html style.css app.js /srv/static/
COPY favicon.svg favicon-16.png favicon-32.png apple-touch-icon.png og-image.png gasmap-sat.jpg gasmap-inset.jpg gasmap-sat-hi.jpg /srv/static/
COPY flags/ /srv/static/flags/
COPY badges/ /srv/static/badges/

ENTRYPOINT ["/usr/local/bin/tls-entrypoint.sh"]
