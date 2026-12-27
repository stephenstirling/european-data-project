# European Data Project

[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/18592/badge)](https://www.bestpractices.dev/projects/18592)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25548706.svg)](https://doi.org/10.5281/zenodo.25548706)
[![CI](https://github.com/stephenstirling/european-data-project/actions/workflows/ci.yml/badge.svg)](https://github.com/stephenstirling/european-data-project/actions/workflows/ci.yml)

A self-hosted dashboard tracking European security metrics — conflict &
ceasefire monitoring, migration, cyber incidents, and defense spending —
pulled periodically from open data sources into your own database.

Live site: <https://eudataproject.com>

- **Licence:** code is [MIT](LICENSE); the hand-compiled data is
  [CC BY 4.0](DATA-LICENSE.md). [Third-party material](THIRD_PARTY.md) keeps
  its own terms.
- **Bugs, corrections and ideas:** open an issue, or see
  [CONTRIBUTING.md](CONTRIBUTING.md).
- **Security problems:** report them privately, see [SECURITY.md](SECURITY.md).
- **Tests:** `pip install -r requirements-dev.txt && pytest`
- **API:** [docs/API.md](docs/API.md)
- **Changes:** [CHANGELOG.md](CHANGELOG.md)

## How it's put together

```
 fetcher ──┐
 (Python,  │  writes rows on a timer
  runs on  ▼
  a loop) ┌────────────┐      ┌─────────┐      ┌──────────────┐
          │  Postgres  │◄─────│   api   │◄─────│  web (nginx) │◄── your browser
          └────────────┘ read │(FastAPI)│ JSON  │ static + proxy│
                              └─────────┘       └──────────────┘
```

- **fetcher** — a container that loops forever: fetch each source, write into
  Postgres, sleep `FETCH_INTERVAL_SECONDS`, repeat. Each source is its own
  file (`fetch_gdelt.py`, `fetch_eurostat.py`, ...) and failures in one don't
  block the others (see `run_all.py`).
- **db** — Postgres with two tables: `metrics` (aggregated numbers over a
  period) and `events` (individual dated incidents). Every source writes into
  this same shape — see `db/init.sql` for the schema and why it's this way.
- **api** — a small FastAPI app that reads from Postgres and serves JSON at
  `/api/metrics`, `/api/events`, `/api/summary`.
- **web** — the actual dashboard (plain HTML/CSS/JS, no build step), served by
  nginx, which also proxies `/api/*` to the api container so the browser only
  ever talks to one origin.

### Where the charts are built

Charts are defined in **Python**, not JavaScript. `api/charts.py` builds each
figure with plotly.py; `/api/chart/{panel}` serializes it to JSON; the browser
hands that straight to plotly.js to draw. So `web/app.js` contains no chart
logic at all — it fetches a figure and calls `Plotly.newPlot`.

**To change how a chart looks, edit `api/charts.py`.** To add a new chart:
add an entry to `CHART_SPECS` in `api/main.py` and a matching
`<div class="chart-card" id="chart-{panel}">` in `web/index.html` — the key
in `CHART_SPECS` must match the id suffix. No JS changes needed.

This is all plotly.py and plotly.js, both MIT licensed and fully self-hosted.
Nothing here uses Chart Studio, a Plotly account, or Dash Enterprise, and the
frontend config explicitly disables the "send data to cloud" modebar button so
nothing can leave your NAS by accident.

One tradeoff worth knowing: plotly.js is a large library (~3.5 MB minified,
though gzip cuts that a lot). Over a home upload link that's a noticeable
first load. If it bothers you, plotly.js publishes smaller partial bundles —
`plotly-basic.min.js` covers scatter and bar, which is everything this
dashboard currently uses. Swap the CDN URL in `web/index.html` to use it.

## Eurostat filters

**Validate them before trusting the data:**

    docker compose run --rm fetcher python fetch_eurostat.py --check

The filter dimension names in `DATASETS` were inferred from Eurostat's
documentation rather than observed from the live API, and Eurostat renames
dimensions between dataset revisions. A wrong name fails in the worst possible
way: the API ignores it, returns nothing, and the fetch logs "upserted 0 rows"
as a success — so the panel looks empty rather than broken.

The check fetches each dataset's actual structure with no filters applied
(sending the configured filters is exactly what would hide the problem),
compares every configured dimension and code against it, and suggests the
closest match when a name is wrong. It writes nothing.

## Energy

**Check the key before deploying:**

    docker compose run --rm fetcher python fetch_agsi.py --check

Two things can only be confirmed against the live API — whether the key is
accepted, and whether `AGSI_EU_CODE` actually returns the Europe-wide
aggregate. The check reports both and prints the latest storage figure, and
writes nothing to the database. If countries populate but the EU panels stay
empty, a wrong aggregate code is the cause.

Gas storage is the only genuinely daily automated series here besides the air
raid alerts — storage operators report every EU underground site each gas day,
and AGSI+ publishes the aggregate about a day later. Free key from
https://agsi.gie.eu/account.

**Attribution is a licence condition, not a courtesy.** GIE allow the data to
be reused or repackaged freely but require a clear indication of GIE as the
source. The panel captions and sources table carry it; keep them.

Four panels: EU fill percentage, absolute TWh in storage, fill by country, and
daily injection against withdrawal. Percentage and volume are shown together
on purpose — the percentage is what gets quoted, the volume is what has to
last the winter, and capacity changes as sites open or mothball so a flat
percentage can hide a shrinking denominator.

`AGSI_EU_CODE` is settable because the aggregate parameter for the EU as a
whole is the thing most likely to differ from the default. If individual
countries populate and the EU series stays empty, that is the setting to
check.

## Freshness and staleness

A data site that silently keeps showing last month's numbers when its fetcher
broke is worse than one that's visibly down. Every fetcher run writes a
`fetch_log` row, and the API judges two separate things per panel:

- **fetcher state** — did the job that feeds this panel last succeed? An
  `error` means something broke on our side: a moved API, an expired key.
- **data age** — how old is the newest data point, measured against that
  panel's own `stale_after_days`? A source can be perfectly healthy while its
  newest figure is eleven months old, which is why the threshold is per-panel
  rather than global. Annual series get 550 days; the real-time alert feed
  gets 2.

Panels show a badge only when something is actually off — `not updating`,
`stale`, `no data`, `not configured`. A badge on every panel would stop
carrying information. Thresholds are set generously on purpose: crying wolf on
an annual series trains the reader to ignore the indicator.

`GET /api/health/sources` returns the per-source state and an overall
`ok`/`degraded`, if you want to wire it to an uptime check.

Sources you haven't configured (no ACLED key, no EuRepoC export) raise
`Skipped` and log as `skipped`, so they show as "not configured" rather than
masquerading as broken.

## Backups

The `backup` service dumps Postgres on a timer — daily by default, keeping 30
days of dailies plus one permanent archive per month.

**Set `BACKUP_PATH` in `.env` to a real NAS share.** The default writes beside
the project, which survives fewer of the failures you actually care about. A
backup inside a Docker volume is lost with the stack it was meant to protect.

Why this matters more than it looks: most series here are re-fetchable —
Eurostat and HRMMU will hand you the same history again. **The GDELT
news-volume series is not.** The DOC API only serves a limited recent window,
so every day the fetcher runs you accumulate history that cannot be rebuilt
from any source. The `fetch_log` is likewise unrecoverable.

The script refuses to keep a dump that fails any of four checks: pg_dump
exiting non-zero, an implausibly small file, no `CREATE TABLE` statements, or
a failed gzip integrity test. Restore instructions are written to
`RESTORE.md` in the backup directory on every successful run, so they're
sitting next to the files when you need them.

Verify a restore occasionally. An untested backup is a guess.

## Logo

The mark sits top-left in the rail as a home link — clicking it returns to the
default tab. It is inlined as SVG rather than referenced as a file, so it
needs no extra request and its gradient can carry its own colour independent
of the theme.

**The rail uses the mark-only cut, not the fine one.** At 38px a 0.70 stroke
renders at roughly a quarter of a pixel and disappears; the coarser outline at
1.6 is what survives at that size. Same gradient, same shape. The full set and
a size table live in the logo zip, but the rule is: below 64px, use a
mark-only file.

The logo keeps its blue rather than being recoloured to the terminal amber.
It is the one place the project's mark appears as itself, and a mark that
changes colour per context stops being a mark.

Favicons, the apple-touch-icon and the Open Graph share card are all generated
from the same source, and `theme-color` matches the gradient's dark stop.

## Tab icons

Each tab carries a small outline icon, inline SVG stroked with `currentColor`
so it inherits the link's colour with no per-state fill rules. Inactive tabs
render them dim; the active tab's icon takes that tab's own accent, the same
colour its charts use, so the colour carries information rather than
decorating. Each link sets a single `--tab` variable that the border and the
icon both read, so a palette change touches one place.

**Icons denote the domain, not the subject.** This matters more than it
usually would. A skull on a casualty tab would be grotesque and a tank glib.
So: opposed arrows for conflict, an arrow through a border for migration, a
node graph for cyber, a shield for defence, a document for sources.

**The accession icon is the twelve-star ring.** Two notes for whoever
maintains this.

*Geometry is tuned for icon size, not copied from the specification.* Star
radius 2.5 with a 0.58 inner ratio — fat, stubby points — on a ring of radius
8.0. At faithful proportions each point lands under a pixel and the whole
thing renders as a fuzzy blob; these survive down to 13px on mobile. It is
also the one solid-filled icon in the set, hence the `rail-icon-solid`
modifier.

*The emblem is protected* under Article 6ter of the Paris Convention. The
Commission permits third-party use without prior authorisation provided it
creates no impression of EU endorsement or affiliation. This site sits closer
to that line than most — it is called *European Data Project*, sits near the
real European Data Portal in name, and publishes Eurostat data — so the
disclaimer under "Before you expose it" is doing real work here and should go
in the page footer before launch, not just the README.

Icons are `aria-hidden` — every tab already has a visible text label, so
announcing them would only duplicate it.

## Mobile

Measured at 390x844 and fixed against what the measurements showed, not
against guesses. Four faults, three of them structural:

1. **Prose was desktop-sized.** Masthead plus section intro ran about 1,100px,
   so on some tabs you scrolled two full screens of text before reaching a
   single number. Now ~450px. On a data site the data should be visible
   without hunting for it.
2. **The Plotly toolbar sat on top of the chart.** Touch devices have no hover
   state, so `displayModeBar: 'hover'` renders it permanently — covering the
   legend and the plot line — and its buttons are unusable without a pointer
   anyway. It is now shown only where `(hover: hover) and (pointer: fine)`
   matches. Pinch and drag still work by touch.
3. **Category charts silently dropped labels.** Ten accession rows in a 190px
   chart made Plotly hide every other country name, so the chart showed ten
   flags and five names — misleading rather than merely cramped. Figures now
   declare the height their rows need (`category_height` in `api/charts.py`),
   the API passes it as `context.min_height`, and the frontend sizes the panel
   to match. This fixes the chart at every width, not just on phones.
4. **Nav wrapped to two lines** and the ticker scrolled sideways with nothing
   to indicate it. Nav is now a single scrolling line (103px down to 49px),
   and both strips scroll-snap with a fade on the right edge.

Charts are *taller* on mobile than the desktop default, not shorter: a phone
has vertical room to spare and horizontal room it does not, so the plot area
is better spent on height.

## Layout across screen sizes

Content width, chart height and column count all step up together at
1500 / 1900 / 2400 / 3000px, driven by `--content-max` and `--chart-h` in
`web/style.css`. The four Ukraine panels sit 2x2 by default and go 4-across at
1900px, which is the width where a single row fits without the charts becoming
letterbox slots. Past roughly 3000px the grid stops growing and centres
instead, because line lengths become unreadable before the screen runs out.

Everything stacks to one column below 1020px. If you add a new grid class,
remember to add it to that stacking rule too — omitting it is the one way to
reintroduce horizontal scrolling on phones.

## Tabs, not one long page

Categories are tabs, routed by URL hash, so `/#accession` is a shareable link
and the browser back button works. Two reasons beyond tidiness:

- **Cold load cost.** The page previously rendered all fourteen panels at
  once: fourteen chart requests, each rebuilding a Plotly figure server-side.
  Panels now render lazily on first view of their tab, so opening the site
  costs whatever that one tab needs (five panels for Ukraine, one for Cyber).
- **Theme switches** only re-render the visible tab; hidden panels are dropped
  from the rendered set and rebuild in the new theme when next opened.

The rail is a proper `tablist` — arrow keys move between tabs, `aria-selected`
tracks state. Adding a tab means adding a `<section role="tabpanel" hidden>`
and a matching `role="tab"` link; the router picks both up automatically.

## Typography

**IBM Plex Mono for everything structural — chrome, labels, figures, axis ticks
— and Newsreader for prose.**

The pairing is deliberate rather than decorative. The caveat text under each
panel is the component doing the most work in this design: it is what stops a
number like "civilian casualties" being read as a complete count. A serif is
measurably more comfortable at that length, so the text most worth reading is
set in the face best suited to being read. Mono keeps everything that should
be scanned rather than read — figures, codes, timestamps — visually separate
from everything that should be read.

Prose sizes step up slightly from the previous sans (Newsreader sets a little
smaller at the same pixel size) and line-heights open up. The CSS variable is
called `--prose`, not `--sans`, because it points at a serif and a misleading
name is how the next edit goes wrong.

Charts are unaffected — `api/charts.py` uses mono throughout, which is correct:
axis labels are scanned, not read.

## Country flags

Bundled PNGs in `web/flags/` — 46 flags, about 31 KB total, rasterised from
`flag-icons` at 60x45 (3x the ~20px display size, so they stay crisp on
high-DPI). Not emoji: emoji flags render as bare letter pairs on Windows, and
Kosovo has no emoji flag at all, since XK is a user-assigned code rather than
an official ISO 3166-1 alpha-2 one.

Code-to-file mapping lives in two places that must match: `FLAG_ALIASES` in
`api/charts.py` and the same constant in `web/app.js`. The aliases exist for
the mismatches that actually bite — Eurostat writes Greece as `EL` and the UK
as `UK`, and the various euro-area aggregate codes get the EU flag.

**Positioning inside charts is fiddlier than it looks.** Flags sit in a gutter
reserved in *data* space, just left of x=0 where the bars start. Two more
obvious approaches both fail: Plotly's `layout.Image` has no pixel offset
(`xshift` is annotations-only), and a paper-fraction offset cannot reliably
clear a fixed-width tick label, because the gap scales with panel width — a
value tuned on a wide panel overlaps the text on a narrow one. Data-space
positioning scales with the axis instead, so it holds at any size.

## Chart interactivity

The charts are interactive. Every one supports:

- **Hover** — a unified readout showing every series at that x position, with
  a spike line tracking the cursor
- **Drag to zoom** into a date range, **double-click to reset**
- **Click a legend entry** to toggle that series (useful on the dual-axis
  casualty chart)
- **Toolbar on hover** — zoom, pan, autoscale, and download as PNG

The toolbar is worth a note: drag-zoom and double-click-reset work with no
toolbar at all, which is why it was initially left off. But nobody discovers
gestures that have no visible control, so a trimmed toolbar now appears on
hover. Its buttons are chosen explicitly rather than filtered from the
defaults, so a future Plotly version can't quietly add one — and its colours
come from the active theme via the `modebar` layout property in
`api/charts.py`, not from CSS.

`scrollZoom` is deliberately off. Enabling it means a scroll gesture over a
chart stops scrolling the page, which on a page this tall is infuriating.

## Light and dark

**Dark is the default for everyone.** The operating system preference is
deliberately not consulted — light is available, but only if the reader asks
for it via the toggle in the left rail. That choice persists in
`localStorage` under `edp-theme`.

The wrinkle worth knowing if you extend this: **figures are rendered in Python,
so CSS cannot recolour them.** `/api/chart/{panel}` therefore takes a `theme`
parameter, and flipping the toggle re-requests every panel rather than
restyling in place. Palettes live in two places that must stay in sync by hand:
`THEMES` in `api/charts.py` (figure colors) and the `:root` /
`:root[data-theme="light"]` blocks in `web/style.css` (page chrome).

The light theme is not an inversion of the dark one, and the first attempt at
it read noticeably worse. Worth recording why, because the obvious diagnosis
was wrong: measured, that version had *higher* text contrast than dark
(13.3:1 vs 11.8:1 for body text). The actual faults were narrower.

1. **The amber stopped being a signal.** It dropped from 9.3:1 on dark to
   5.4:1 as a muddy brown on white, so the one colour tying the design
   together — rail mark, peak markers, feed timestamps, leader bar — lost its
   presence. Restored as a saturated burnt orange that still clears AA.
2. **Pure white panels with near-black text were too harsh** for a dense page
   you stare at. Editorial light designs use off-white grounds and softer ink,
   not maximum contrast. Panels are now a warm `#f8f5ee` on an `#e6e1d6`
   field, which also suits Newsreader far better than a neutral grey did.
3. **Chart accents had been darkened for contrast and went muddy.** They are
   now saturated mid-tones chosen for a light ground, not darkened versions of
   the dark palette. The gradient floor pales toward the warm panel tone
   rather than toward white, which previously made the smallest bars vanish.

Current light ratios: body text 13.6:1, caveats 6.0:1, amber 4.6:1 — all AA;
source labels 3.4:1, AA-large, which is appropriate for 10px metadata.

## A trap in the panel definitions

Several sources store a Europe-wide aggregate AND the individual member states
under the same `metric_name`. An unfiltered query returns both, which plots
twenty countries on top of the aggregate — visible as a vertical smear
wherever their dates coincide.

Panels therefore carry an optional `country`:

- omitted — every row (correct when a panel aggregates, or when the source
  only ever stores one geography, as GDELT does)
- `EU_AGGREGATE` — only the row with `country IS NULL`
- a code such as `"EU27_2020"` — only that geography

This bit gas storage on the day it was added, and had already been quietly
wrong on defence expenditure, where Eurostat stores one row per country. If
you add a panel against a per-country source with `aggregate: False`, set
`country`.

## Panels carry their own context

Each panel is defined once in `PANELS` in `api/main.py`, and that definition
carries more than a query. It carries `measures` (what the series counts),
`caveat` (how it can be misread), `source`, and `cadence`. The API sends those
fields alongside the figure, and the frontend renders them under every chart.

This is deliberate: a number like "civilian casualties" is actively misleading
without the note that it is a verified minimum. Keeping the caveat in the same
object as the data means the two can't drift apart — you can't add a chart and
forget its caveat, because the caveat is part of the chart's definition.

## What's wired up out of the box

| Source | Provides | Needs a key? | Status |
|---|---|---|---|
| [GDELT](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/) | News coverage volume + article feeds, all five categories | No | Live every cycle |
| [Eurostat](https://ec.europa.eu/eurostat/api/dissemination) | Asylum, border refusals, Ukraine temporary protection, defence spending | No | Live every cycle |
| [UN HRMMU](https://ukraine.ohchr.org/en/reports/protection-of-civilians) | Verified civilian casualties in Ukraine | No | CSV, seeded — add a row monthly |
| [Bruegel](https://www.bruegel.org/dataset/european-natural-gas-imports) | Monthly EU imports of Russian and total LNG | No | CSV, seeded — add a row monthly |
| [alerts.in.ua](https://devs.alerts.in.ua) | Ukraine air raid alerts by oblast | Yes (free token) | Written, no-op until token set |
| [ACLED](https://acleddata.com) | Georeferenced conflict events | Yes (free registration) | Written, disabled by default |
| [EuRepoC](https://eurepoc.eu) | European cyber incidents | Only for live API | CSV loader, needs their export |
| Council of the EU | Accession chapter progress + milestones | No | CSV, checked to 22 December 2026 |
| [GIE AGSI+](https://agsi.gie.eu/account) | EU gas storage levels and daily flows | Yes (free) | Written, no-op until key set |
| [Bruegel](https://www.bruegel.org/dataset/eu-candidate-countries-acquis-alignment-dataset-2020-2025) | Acquis alignment scores, 1–100 | No | CSV loader, needs their export |

### On accession data

Accession has no API, but it barely needs one — Accession Conferences happen a
handful of times a year, so `data/accession_chapters.csv` and
`data/accession_milestones.csv` are hand-maintained and ship current as of
**23 December 2026**, verified against Council of the EU records. Add a row after
each conference.

State at that date: Montenegro has opened all 33 chapters with 27
provisionally closed; Albania all 33 with 7 closed; Serbia 22 opened, 2 closed;
Ukraine and Moldova all 33 opened, none closed; Türkiye 16 opened, 1 closed,
with talks at a standstill since June 2018. North Macedonia, Bosnia and
Herzegovina, Georgia and Kosovo have none opened.

**Why chapter counts rather than a cluster matrix.** A cluster-by-cluster grid
would look better, but Serbia's per-cluster status could not be verified to the
same standard as its chapter totals, and a tracker with wrong cells is worse
than a plainer one with right numbers. Chapter counts are stated directly in
Council records for every candidate.

Bruegel's alignment scores are **not** included here, because the dataset is
theirs to distribute. Download their dataset, check the real column
headers, and set `BRUEGEL_COLUMN_MAP` in `fetcher/fetch_accession.py`.

### On Ukraine data specifically

**There is no live ceasefire-violation feed.** The OSCE Special Monitoring
Mission recorded violations directly — over 1.5 million of them between 2016
and 2021 — until its mandate expired on 31 March 2022, when Russia blocked
renewal. Nothing replaced it. Any dashboard claiming a live violation count is
either using a proxy or making it up.

What does exist, in descending order of reliability:

1. **Eurostat temporary protection** (`migr_asytpsm` grants, `migr_asytpspop`
   beneficiaries) — Ukraine-specific via `citizen=UA`, monthly, official, and
   on the same keyless API already wired up. The most solid Ukraine series here.
2. **HRMMU civilian casualties** — authoritative but published monthly in
   arrears, and explicitly *verified minimums* rather than estimates. Manual
   entry, seeded through July 2026 in
   `fetcher/data/hrmmu_civilian_casualties.csv`.
3. **alerts.in.ua air raid alerts** — the only genuinely real-time source in
   the project. Request a free token at devs.alerts.in.ua. Note the default
   30-minute fetch interval is coarse for this; drop
   `FETCH_INTERVAL_SECONDS` if you want a usable alert series.
4. **GDELT Ukraine coverage** — immediate, but measures attention, not events.

GDELT gives you a **media-attention signal** (how much news coverage
mentions ceasefire violations, cyberattacks, etc.) — it's a good trend line
but not a verified event count. ACLED is the more authoritative source for
actual conflict events; it's left off by default because it needs a key and
its data is CC BY-NC (non-commercial, attribution required) — read their
terms before you rely on it for anything public-facing.

**Defence spending** now uses Eurostat's government expenditure by function
(`gov_10a_exp`, COFOG code GF02 = defence) rather than a news proxy. Note this
is the COFOG definition, which differs from NATO's — the figures will not match
NATO's published numbers, and they lag by a year or more. The panel shows the
official series and the news signal side by side precisely so that lag is
visible.

## Preflight

    sh preflight.sh

Run it on the NAS before the first start. It does not check DNS or
certificates — those live in DSM, not in this project. It checks the things that fail
*silently* once running — a backup folder the container cannot write to, a
port already taken by another container, a `SITE_URL` that would break the
share cards, a Postgres password still set to `change-me`. Exits non-zero if
anything is actually wrong.

## Running it on your Synology

You said Container Manager is already set up, so:

1. **Get the project onto the NAS.** Easiest via File Station: create a
   shared folder (e.g. `docker/european-data-project`) and upload this
   whole folder into it. (Or SSH in and `git clone` / `scp` it over if you
   prefer.)
2. **Create your `.env`.** Copy `.env.example` to `.env` in that same
   folder and set a real `POSTGRES_PASSWORD`.
3. **Set the ACL on the backup folder — do this before first start.**
   Create the folder you pointed `BACKUP_PATH` at, then in File Station
   right-click it, Properties, Permission, and add **Everyone: Read & Write**
   (apply to this folder, sub-folders and files).

   Skipping this is the single most likely way to lose data here. DSM shared
   folders carry ACLs that do not grant the container write access, so
   `pg_dump` fails — and because the backup service logs the failure and
   carries on, it fails silently every night until you go looking. The
   database itself lives in a Docker-managed volume and is unaffected, which
   is exactly why the problem stays invisible.

   The same applies to `fetcher/data/` if you ever write to it rather than
   just reading the seeded CSVs.

4. **Start the stack.**
   - *Via Container Manager GUI:* open **Project → Create**, point it at
     the folder containing `docker-compose.yml`, and let it build. DSM 7.2+
     reads the compose file directly.
   - *Via SSH:* `cd` into the folder and run:
     ```
     docker compose up -d --build
     ```
5. **Check it's alive.** `docker compose logs -f fetcher` should show each
   source being fetched every `FETCH_INTERVAL_SECONDS`. Then visit
   `http://<synology-ip>:8080`.

The db container publishes no port to the host — Postgres is only reachable
from inside the compose network — so nothing extra to lock down there.

## HTTPS and going public

`TLS_MODE` in `.env` picks how the site is fronted.

### proxied (default) — TLS terminates upstream

This container serves plain HTTP; something in front holds the certificate.

#### Quickstart: go live on the DDNS hostname, before buying a domain

If the NAS already publishes other services over HTTPS on a
`something.yourname.synology.me` address, the certificate behind them is very
likely a Synology-issued wildcard for `*.yourname.synology.me`. If so, a new
subdomain needs **no new certificate** — it is already covered.

Check first: Control Panel, Security, Certificate. If a certificate's subject
or alternative names include `*.yourname.synology.me`, the rest is two steps.

1. Control Panel, Login Portal, Advanced, Reverse Proxy, Create:
   - Source: **HTTPS**, `edp.yourname.synology.me`, port **443**
   - Destination: **HTTP**, `localhost`, port **8080**
2. Set `SITE_URL=https://edp.yourname.synology.me` in `.env` and restart.

That is a real, publicly trusted certificate — the same one the other services
use — so there is no browser warning and nothing to install on any device. It
also means the site can be live and tested before the domain question is
settled. Swapping to a bought domain later is a new proxy rule and a changed
`SITE_URL`; nothing else in the stack changes.

If the existing certificate is NOT a wildcard, request one: Control Panel,
Security, Certificate, Add, "Get a certificate from Let's Encrypt", and tick
the DDNS hostname. Synology's DDNS service issues these free.

#### Route A: your own domain, DSM holds the certificate

DSM already occupies ports 80 and 443, so let it own the front door.

1. Point the domain's A record at your WAN IP, or CNAME it at the DDNS
   hostname if the IP is dynamic.
2. Forward **only** 80 and 443 on the router to the NAS. Do not forward 8080,
   and do not forward DSM's admin ports 5000/5001.
3. Control Panel, Security, Certificate, Add, Let's Encrypt. Enter the apex
   domain, and add `www.` as an alternative name in the same request — doing
   it in one go avoids a second certificate later.
4. Control Panel, Login Portal, Advanced, Reverse Proxy: source
   `HTTPS / yourdomain.org / 443` to destination `HTTP / localhost / 8080`.
   Add a second rule for `www.` if you issued the certificate for it.
5. Control Panel, Security, Certificate, **Settings** — assign the new
   certificate to both hostnames. The dialog is scrollable and the new
   hostnames are usually at the bottom; it is easy to save without having
   actually assigned them.

**If validation fails, check Cloudflare first.** Let's Encrypt's HTTP-01
challenge hits port 80 on the address the DNS resolves to. If the record is
proxied through Cloudflare (orange cloud), that is Cloudflare, not the NAS,
and validation fails. Set the record to DNS-only (grey cloud) while issuing,
then turn proxying back on. Other causes, in rough order of likelihood: port
80 not actually reachable from outside, router UPnP fighting the forward, an
ISP that blocks port 80 or uses CGNAT. Let's Encrypt rate-limits repeated
failures, so fix the cause before retrying rather than retrying blind.

#### Route B: Cloudflare Tunnel (recommended once public)

Step-by-step for this project's domain is in **TUNNEL.md**.

Included as an opt-in compose profile:

    docker compose --profile tunnel up -d

Create the tunnel at one.dash.cloudflare.com (Zero Trust, Networks, Tunnels),
point its public hostname at `http://web:80`, and put the token in
`CLOUDFLARE_TUNNEL_TOKEN`. The tunnel dials out to Cloudflare, so nothing
needs forwarding on your router and your residential IP stays private.

**Why this is the recommendation.** Do the arithmetic on a first visit: about
1 MB once `plotly-basic` replaced the full bundle, of which the chart library
is still the largest part. On a typical domestic upload link that is roughly
two to five concurrent first-time visitors per second before saturation — and saturating it takes out everything else on your home
connection, including the NAS as a file server. Cloudflare's free tier caches
that payload at the edge, so repeat visitors never reach your line. It also
brings its own certificate, so `TLS_MODE=proxied` works with no DSM
certificate setup.

The honest counterargument is that it puts a third party in front of your
traffic and creates a dependency on them. For a public-interest project that
is a real consideration. Given the origin is a home network, it still seems
the better trade.

**Why the container doesn't redirect to HTTPS in this mode.** Upstream
terminates TLS and forwards over plain HTTP. If this container redirected to
HTTPS it would send the browser back to the front door, which would forward
as HTTP again, and so on — an infinite loop. The front door owns the
redirect.

### selfsigned — LAN only

Generates a local CA and a server certificate on first start, serving HTTPS
on 8443. Right when there's no domain and no internet exposure; it means a
trust-store install on every device, and on a public site it would train
visitors to click through security warnings. Set `TLS_HOSTNAMES` and
`TLS_IPS` before first start — browsers match Subject Alternative Names and
ignore the Common Name, so a name missing from that list fails validation
even with the CA trusted. Trust instructions are written to
`TRUST-THIS-CA.md` in the certificate volume.

**No HSTS in this mode, deliberately.** HSTS makes Chrome remove the "Proceed
anyway" link, which on a privately signed certificate can lock you out of
your own dashboard.

## Editing code without a rebuild

`api/` and `fetcher/` are bind-mounted read-only, so editing a `.py` file only
needs a project **Restart**. This is deliberate: Synology Container Manager's
**Build** does not rebuild an image when the source changes — it reuses the
existing one — so baked-in code silently stays old. A rebuild is only needed
for `requirements.txt`, a `Dockerfile` or the compose file, and for those you
must delete the old image under Image first.

## Editing the site without a rebuild

`./web` is bind-mounted read-only into the container, so editing `style.css`,
`app.js`, `index.html` or a flag takes effect on refresh. No Container
Manager rebuild.

The startup script (`tls-entrypoint.sh`), `csp-hashes.sh` and the nginx
templates are read from the same folder, so changing them needs a container
restart. A rebuild is only needed after changing `backup/` or a `Dockerfile`,
and for that you must delete the old image first, as above.

Note that `web/index.html` is a **template**, not the served file. The
entrypoint renders it with `SITE_URL` substituted into `/run/generated/`,
which is a tmpfs. Two consequences: editing it needs a container restart
rather than just a refresh, and the unrendered template with its
`__SITE_URL__` placeholders is never reachable over HTTP.

## Container hardening

Every service runs with `no-new-privileges` and all Linux capabilities
dropped, adding back only what each genuinely needs — nginx gets
`NET_BIND_SERVICE`, `SETUID` and `SETGID` to bind port 80/443 and drop its
workers from root; Postgres gets the five it needs to manage its data
directory.

`read_only: true` is set everywhere except Postgres. The web container can
manage it because everything it writes — the rendered index.html, robots.txt,
sitemap.xml, the proxy cache and nginx's pid file — goes to tmpfs. Postgres is
the exception on purpose: it writes to its data directory, `/var/run` and
`/tmp` in normal operation, and making those tmpfs would put the
write-ahead log in RAM.

**Memory limits** are set on every service, totalling a 2.6 GB ceiling. These
are ceilings, not reservations — real usage is far lower, roughly 10 MB for
nginx, 80 MB for the API and a few hundred for Postgres once its buffers fill.
They exist to stop a runaway fetch or an expensive query taking the whole box
down, not to ration a scarce resource.

They are sized for a DS220+ with a RAM upgrade (2 GB soldered plus an 8 GB
SODIMM, so about 10 GB). On a stock 2 GB machine they are far too generous —
drop `db` to 384m, `api` and `fetcher` to 192m, `backup` to 96m and `web` to
64m, which gives a 928 MB ceiling and still runs comfortably.

Worth knowing: Synology officially specify a 6 GB maximum for this model. A
single 8 or 16 GB module generally works and DSM reports the full amount, but
it is outside the supported configuration — check Resource Monitor shows what
you expect rather than assuming.

**Postgres is tuned** rather than left on its defaults, which assume a machine
that might only have 256 MB: `shared_buffers` 256MB, `effective_cache_size`
768MB, `work_mem` 16MB. Every `/api/chart` request runs a query, so this is
the cheapest performance win available. The settings are sized against the
1 GB container limit — if you change that limit, change `shared_buffers` with
it, keeping it near a quarter.

## Caching and rate limiting

Both matter much more once the site is public, because `/api/chart/` is
expensive: every request runs a query and builds a Plotly figure in Python.
Uncached, a modest traffic spike is the most plausible way to make a NAS
unresponsive.

- **API responses cache for 5 minutes** in nginx. Figures only change when the
  fetcher runs (default every 30 minutes), so this costs nothing in freshness.
  `proxy_cache_lock` means one render serves everyone waiting rather than a
  stampede when a popular chart expires, and `proxy_cache_use_stale` keeps the
  last good response on screen if the API is down. Responses carry
  `X-Cache-Status` so you can confirm it's working.
- **Rate limits**: 10 req/s with burst 20 on `/api/`, 30 req/s with burst 40
  on everything else, plus a 24-connection cap per address. Over the limit
  returns 429.
- **Real client IPs** are read from `X-Forwarded-For`, trusted only from
  private ranges. Without this every visitor shares one rate-limit bucket and
  your logs record the proxy's address.

## SEO and sharing

Set `SITE_URL` in `.env` before going live. Canonical, Open Graph and JSON-LD
tags all need an absolute URL, and link scrapers resolve them with no page
context, so a relative path is useless. `index.html` ships as a template with
a `__SITE_URL__` placeholder that the entrypoint fills in on every start —
rendered from a pristine copy each time, so restarts can't double-substitute.

What's in place:

- **Open Graph and Twitter cards** with a generated 1200x630 share image. For
  a niche data site this is probably the highest-value item here: most traffic
  will come from links pasted into Slack, Mastodon and newsletters rather than
  from search rankings, and an unstyled bare-URL link gets far fewer clicks.
- **schema.org/Dataset structured data.** Google runs a dedicated Dataset
  Search vertical, and a site publishing exactly these series is a genuine
  fit — this is the route to being found by researchers rather than by
  general search. Declares the API endpoints as distributions, plus keywords,
  spatial and temporal coverage, and source citations.
- **Meta description, canonical, favicon set, theme-color.**
- **robots.txt and sitemap.xml**, generated at start. `/api/` is disallowed:
  crawling it produces figure renders that are useless to index and expensive
  to generate.
- **Topic pages.** `/energy/`, `/accession/` and the rest are static files in
  `web/<topic>/`, cut from `web/index.html` by `tools/build_seo.py`. Edit titles
  and descriptions in `tools/topics.py`. For another domain, run the script with
  `SITE_URL=https://yourdomain.org`.
- **Static panel content.** Run `python3 tools/build_seo.py` after editing
  `PANELS` in `api/main.py`. It bakes every panel's title, source, description
  and caveat into `web/index.html` as real markup, taking the static body from
  ~420 to ~1,050 words. The frontend replaces those blocks when it renders, so
  there is no duplicate copy to keep in sync — it's a progressive-enhancement
  baseline. A manual step because the web image doesn't have the API source in
  its build context; the script is idempotent.

### What is deliberately not done

**Path-based routing.** The tab router is hash-based (`/#accession`), and
search engines ignore fragments, so the whole site is one indexable URL rather
than seven. Converting to real paths would mean reversing the `=404` rule in
the nginx config and adding History API routing. For a single-page data tool
whose value is the current state of the numbers, seven indexed URLs is
unlikely to be worth that. The sitemap therefore lists one URL — listing
per-tab URLs that don't exist as pages would be worse than listing none.

## Crawlers and bandwidth

**Plotly is loaded as `plotly-basic.min.js`, not the full bundle.** This
dashboard draws only scatter and bar traces, and the slim build covers both:
0.39 MB gzipped against 1.33 MB — 70% off the largest asset on the page.
Verified rendering identically, dual y-axes and flag layout-images included.
If you ever add a map, 3D or statistical trace type it will silently fail to
draw; switch the script tag in `web/index.html` back to `plotly.min.js`.

**AI crawlers are allowed by default.** `BLOCK_AI_CRAWLERS=true` in `.env`
disallows the training crawlers while keeping search engines. Allowing is a
deliberate default: this site publishes `schema.org/Dataset` metadata
specifically so researchers and search engines find it, and blocking
indiscriminately works against that goal.

It stops being a preference in one case. **If you enable ACLED**, its data is
CC BY-NC. Bulk ingestion into commercial AI training sits badly with a
non-commercial licence, and you would be the party republishing it. Switch
the flag on at that point.

Either way, robots.txt only binds crawlers that choose to honour it. The rate
limiting already in nginx, and a CDN in front, are what actually stop
badly-behaved scrapers.

**Deliberately not done:** user-agent blocking in nginx (trivially spoofed,
endless whack-a-mole, and a CDN does it properly) and any WAF or CAPTCHA
layer. The attack surface here is small — public read-only data, no
authentication, no user input, no write endpoints — so the realistic failure
mode is resource exhaustion, not compromise. Defending the wrong threat costs
complexity and buys nothing.

## Analytics

Set `GA_MEASUREMENT_ID` in `.env` to your own GA4 measurement ID to turn
analytics on. Leave `GA_MEASUREMENT_ID` blank to turn analytics off entirely: nothing loads,
no banner appears, and the Content-Security-Policy stays strict.

Verified against the real ID and the production CSP: before consent, zero
requests to Google and zero cookies; on accept, `gtag.js` loads with the
correct ID and no CSP violations either side.

One GA setting worth a look before traffic arrives: Admin, Data retention.
GA4 defaults user-level data to **2 months**; 14 is the maximum and usually
what people actually want. It is not retroactive, so changing it later does
not recover what was already discarded.

**Consent is real, not decorative.** Google Consent Mode v2 defaults to denied
before anything runs, `gtag.js` is not fetched at all until a visitor accepts,
and declining is stored so they are not asked again. Verified end to end:
with analytics configured and no choice made, the browser issues zero requests
to Google and sets zero cookies.

**Do Not Track and Global Privacy Control are treated as a decline** without
showing the banner. Someone who has already told their browser not to track
them should not have to say it again, and asking anyway is what makes consent
banners worthless.

**Accept is not styled louder than Decline.** Making the accept button the
obvious one is a dark pattern, and EU guidance treats equally prominent
choices as a condition of valid consent.

**`script-src` uses hashes, not `'unsafe-inline'`.** The entrypoint extracts
every inline `<script>` from the rendered index.html, sha256s it, and writes
those hashes into the policy at startup. Computing them at runtime rather than
baking them into the image is what makes this compatible with both the GA id
substitution and the bind-mounted, live-editable index.html — a precomputed
hash would go stale the moment either changed, and fail silently because the
browser simply declines to run the script.

If extraction ever returns nothing the entrypoint keeps `'unsafe-inline'`
rather than shipping a policy that blocks the site's own scripts. A weaker
policy is recoverable; a blank dashboard on a NAS you are not sitting next to
is not.

Verified against a real browser rather than by inspection: served with a
hash-only policy, Chromium reports zero CSP violations and the inline blocks
execute. The first attempt at this produced plausible-looking hashes that were
all wrong, because the browser counts the newlines either side of the script
body and the extractor was stripping them.

**The CSP is widened only when analytics are configured.** The entrypoint adds
`googletagmanager.com` to `script-src` and the Google Analytics hosts to
`connect-src` and `img-src` at startup, and only if an ID is set — leaving
those hosts permanently allowed would weaken the policy for deployments that
never switch analytics on.

### Worth considering instead

For a site whose whole framing is independent and careful about data, sending
visitor data to Google is a slight tension, and the banner is a cost every
visitor pays. Self-hosted alternatives run as one more container on the same
NAS, set no cookies, need no consent banner at all, and keep the data on your
hardware: **Umami**, **Plausible** (self-hosted) or **GoatCounter**. There is
also **GoAccess**, which parses the nginx logs you already have and needs no
client-side JavaScript whatsoever.

## Privacy and independence

**Access logs are anonymised at write time.** A full IP is personal data under
GDPR and nginx logs one by default; the `anonymised` log format truncates
first — IPv4 to /24, IPv6 to /32. Rough geographic origin survives, and so
does the ability to spot one source hammering the API, but a connection cannot
be identified. Truncating at write rather than rotating later is deliberate:
there is no window in which the full address is on disk.

**The independence disclaimer** sits in the rail on every tab, with the full
statement under Sources. It is not in a footer because the name is what
invites the assumption of EU affiliation, so the correction belongs next to
the name rather than below the fold.

**The privacy note under Sources** describes what is actually true of this
build: truncated logs, analytics that load nothing before consent, and a theme
preference plus consent choice held in local storage on the visitor's own
device. If you change any of those, change the note.

## Before you expose it

- Don't forward DSM's admin ports (5000/5001). Enable the DSM firewall and
  auto-block.
- ~~IP logging~~ — done, both halves. Addresses are truncated *at write time*
  (IPv4 loses its final octet, IPv6 everything after the /32 prefix), so there
  is no window in which a full address exists on disk. Rough origin and
  single-source abuse detection both survive. A privacy note under Sources
  describes it, along with what local storage holds.
- ~~Independence disclaimer~~ — done. A short line sits in the rail on every
  tab, with the full statement under Sources. It is in the rail rather than a
  footer because the name is what invites the assumption, so the correction
  belongs beside the name.
- Check each source's terms before publishing their data onward. ACLED in
  particular is CC BY-NC, which is why it ships disabled.

### Exposing it outside your network (optional)

If you want this reachable from outside your LAN, use DSM's own reverse
proxy rather than opening the `8080` port directly on your router:
**Control Panel → Login Portal → Advanced → Reverse Proxy**, pointing a
subdomain at `localhost:8080`, plus a Let's Encrypt certificate under
**Control Panel → Security → Certificate**. Keep the `db` and `api`
containers unpublished either way — only `web` needs to be reachable.

## Adding another data source

1. Add columns/rows to `metrics` or `events` — the existing schema should
   already fit (check `db/init.sql`).
2. Write `fetcher/fetch_<source>.py` following the shape of the existing
   ones: pull data, call `upsert_metric` / `upsert_event` from `common.py`.
3. Add it to the `FETCHERS` list in `fetcher/run_all.py`.
3b. Add a `PANELS` entry in `api/main.py` — including `measures` and `caveat`,
   which are not optional — and a `<div class="panel" data-panel="...">` in
   `web/index.html`. The frontend needs no other change.
4. If it's a new category (beyond conflict/migration/cyber/defense), add a
   matching `<section>` in `web/index.html`, an accent color in
   `web/style.css`, **and** the same accent hex in `ACCENTS` at the top of
   `api/charts.py` — the two are kept in sync by hand.

## A note on attribution

Every source here has its own terms — GDELT's usage note, Eurostat's copyright
policy, ACLED's CC BY-NC terms, EuRepoC's citation request. The footer on the
dashboard lists them, but if this goes fully public, read each source's terms
page and credit them the way they ask.
