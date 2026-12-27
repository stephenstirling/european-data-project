# Deploying on the Synology

A short path from a zip on your phone to a live site. Detail and reasoning
live in README.md; this is just the order of operations.

## 1. Get the files onto the NAS

File Station, into `docker/european-data-project/`. Upload the unzipped
folder, or upload the zip and extract in place.

## 2. Make the backup folder writable

Create the folder you will point `BACKUP_PATH` at. Right-click it in File
Station, Properties, Permission, add **Everyone: Read & Write**, apply to
sub-folders and files.

This is the step that fails silently if skipped: `pg_dump` cannot write, the
backup service logs it and carries on, and nothing visible breaks until you
need a restore.

## 3. Write `.env`

Copy `.env.example` to `.env` and set at minimum:

    POSTGRES_PASSWORD=<something long>
    WEB_PORT=8080
    SITE_URL=https://eudataproject.com   # or the DDNS name while testing
    BACKUP_PATH=/volume1/<share>/edp-backups
    TLS_MODE=proxied

Check 8080 is not already taken by another container first.

Optional, each enabling one more source:

    AGSI_API_KEY=          # gas storage — agsi.gie.eu/account
    ALERTS_IN_UA_TOKEN=    # Ukraine air raid alerts — devs.alerts.in.ua
    GA_MEASUREMENT_ID=               # optional; blank turns analytics off

## 4. Preflight

    sh preflight.sh

Checks the things that fail quietly: backup writability, port collisions,
placeholder passwords, `SITE_URL` format. Exits non-zero if something is
actually wrong.

## 5. Build and start

Container Manager, Project, Create, point it at the folder. Or over SSH:

    docker compose up -d --build

First build takes a few minutes. Watch the fetcher:

    docker compose logs -f fetcher

## 6. Front door

Two routes. If the domain is going through Cloudflare Tunnel, follow
**TUNNEL.md** instead of this section — it needs no certificate here, no
reverse proxy rule and no forwarded ports.

Otherwise:

If DSM already serves other things over HTTPS at
`something.<yourname>.synology.me`, that certificate is probably a wildcard
and already covers a new subdomain. Confirm under Control Panel, Security,
Certificate.

Then Control Panel, Login Portal, Advanced, Reverse Proxy, Create:

- Source: **HTTPS**, `edp.<yourname>.synology.me`, port **443**
- Destination: **HTTP**, `localhost`, port **8080**

Do not forward 8080 on the router. The proxy is the only public door.

## 7. Check it

- the site loads over HTTPS at whichever hostname you configured
- `/healthz` returns `ok`
- `/api/health/sources` shows each fetcher's state
- If a key is set: `docker compose run --rm fetcher python fetch_agsi.py --check`

## Afterwards

- Add the backup folder to Hyper Backup. The Postgres volume is not enough on
  its own — the GDELT history it holds cannot be re-fetched from anywhere.
- Editing `web/style.css`, `web/app.js` or a flag takes effect on refresh.
  Changing `api/`, `fetcher/`, `web/index.html`, the web startup script or the
  nginx templates needs a restart.
- Moving to a bought domain later is a new proxy rule, a new certificate and
  a changed `SITE_URL`. Nothing else in the stack changes.

## Deploying updates after setup (one step)

The `updater` service watches GitHub for a tag named `deploy-*`. To put a
version live, push a tag on that commit:

    git tag deploy-2026-12-17a && git push origin deploy-2026-12-17a

or create a release with that tag name from the GitHub website or app. Within
five minutes the NAS copies that version's `api/`, `web/` and `fetcher/`
folders into place and restarts those three containers. `.env`, backups and
the fetcher's state files are never touched. Changes to `docker-compose.yml`
are logged but not applied: those still need Container Manager > Build.

Roll back by tagging an older commit with a newer `deploy-*` name. The tag
currently live is recorded in `.deployed-tag` in the project folder.

One-time setup: create a fine-grained personal access token on GitHub
(Settings > Developer settings > Fine-grained tokens) limited to this one
repository, with only "Contents: Read-only", and add it to `.env` as

    UPDATER_GITHUB_TOKEN=github_pat_...

## Uptime alerts

`.github/workflows/uptime.yml` checks the live site from GitHub every two
hours. If the home page or the data-health endpoint fails, or a source's
fetcher is failing, it opens an issue titled "Site check failing", which
GitHub emails to you; the issue closes itself when checks pass again.
