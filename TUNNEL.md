# Cloudflare Tunnel — eudataproject.com

Finishing the setup that was started in the dashboard. Do these in order; the
tunnel cannot be pointed at a hostname until the zone is active.

## Where things stand

Steps 1 and 3 below are **already done**. The zone is created and activated,
and the six Squarespace records have been deleted, leaving only the three TXT
records that should stay.

**Only step 2 is outstanding**, and it blocks everything after it.

## 1. Activate the zone — DONE

Nameservers assigned to this zone:

    dolly.ns.cloudflare.com
    tadeo.ns.cloudflare.com

## 2. Point Squarespace at them — OUTSTANDING

account.squarespace.com, Domains, `eudataproject.com`, DNS, **Domain
Nameservers**, "Use custom nameservers". Replace the four
`nscN.squarespacedns.com` entries with the two above.

Squarespace asks for a 6-digit authenticator code before it will let you edit
this, which is why it could not be done unattended.

**Check DNSSEC is off first.** If a DS record is published and the
nameservers change underneath it, the domain stops resolving entirely rather
than failing gracefully.

Propagation is usually minutes but can take hours. Cloudflare emails when the
zone goes Active. Everything below waits for that.

## 3. Clean up the imported records — DONE

The four apex A records, the `www` CNAME and the `_domainconnect` CNAME have
been deleted. The three TXT records were kept on purpose: SPF `v=spf1 -all`
declares that this domain sends no mail, with DKIM and DMARC behind it, which
stops anyone spoofing addresses at it. Leave them.

## 4. Create the tunnel

one.dash.cloudflare.com, Networks, Tunnels, **Create a tunnel**, choose
**Cloudflared**. Name it something like `edp-nas`.

Cloudflare then shows install commands — **ignore them**. The `cloudflared`
container is already in `docker-compose.yml`. Only the token matters: it is
the long string after `--token` in the command shown. Copy it.

Put it in `.env`:

    CLOUDFLARE_TUNNEL_TOKEN=eyJhIjoi...

## 5. Route the hostname

Still in the tunnel setup, **Public Hostnames**, add:

| Field | Value |
|---|---|
| Subdomain | *(blank)* |
| Domain | `eudataproject.com` |
| Path | *(blank)* |
| Service type | `HTTP` |
| URL | `web:80` |

`web:80` is the container name on the Docker network — not an IP and not a
host port. cloudflared resolves it internally.

Add a second hostname for `www` if you want it, same service.

Saving this creates the DNS record automatically. That is why step 3 has to
happen first.

## 6. Set the rest of .env

    SITE_URL=https://eudataproject.com
    TLS_MODE=proxied
    WEB_BIND=127.0.0.1

`WEB_BIND=127.0.0.1` is worth understanding: cloudflared reaches the web
container over the Docker network, so the published host port is never used.
Binding it to loopback means nothing on your LAN can reach the dashboard
directly either — the tunnel becomes the only route in, from anywhere.

Do not forward any ports on the router. That is the entire point of a tunnel:
it dials out to Cloudflare, so there is no inbound path to your network at
all, and your home IP is never published.

## 7. Start it

    docker compose --profile tunnel up -d --build

The `--profile tunnel` is required — cloudflared does not start without it.

Check:

    docker compose logs -f cloudflared     # should register 4 connections
    docker compose logs -f web

Then load `https://eudataproject.com`. The certificate is Cloudflare's, issued
automatically, valid immediately.

## If it does not come up

**Tunnel shows connected, site 502** — cloudflared reached Cloudflare but not
the web container. Check the public hostname URL is `web:80` rather than
`localhost:8080`.

**Site shows the Squarespace page** — nameservers have not propagated yet, or
the A records from step 3 are still present.

**Certificate warning** — the zone is not Active yet. Cloudflare will not
issue until it controls the nameservers.
