# Changelog

## Unreleased

- Phone layout: a Sections button that lists every section, four headline figures
  in view together, a one-line status bar, a shorter introduction and larger text.
  Headline figures now open the section they come from, on any screen.
- Russian gas page updated for the first day of the LNG ban: the last cargoes, the
  court challenges, and a source that disagrees with the 2026 trend.
- Charts no longer fail when sections are opened quickly: the page makes six
  requests at a time and retries when the server is busy, and the API queues for
  database connections and closes each one.
- New page, /incident-record/: nine suspected sabotage cases, from the first claim
  to what investigators and courts found, with separate labels for the cause, who
  did it and who ordered it.
- The API can use its own database login that can only read. See
  db/readonly-role.sql. plotly.py 7.3.0 and Alpine 3.25.
- Finland: police confirmed on 27 December that the object was a Russian Kh-101.
- Barič: death toll updated to 20, and the claims about who was responsible
  reworded to show they are preliminary.
- New page, /russian-gas/: whether Russian LNG still reaches the EU, the legal
  deadlines, what the ban leaves out and where official figures disagree. Adds a
  chart of Russia's share of EU LNG imports. The LNG chart moved there from Energy.
- Electricity price charts withdrawn: SMARD, the original source, asks that
  wholesale prices not be used while it reviews their licensing. The fetcher is
  off, and stored prices are no longer returned by the API.
- Defence: a section on the suspected Russian cruise missile shot down over
  Finland on 23 December.
- Accession: Canada joining SAFE and the December Erasmus+ announcement added;
  the summit statement is now quoted exactly.
- Gas storage by country shows every country, and the EU is labelled "EU".
- Charts with more than three lines give each its own colour, and the 2% and
  3.5% labels no longer overlap on phones.
- Charts that show only the largest ten say so.
- Sources table: each source is a card on phones, so its terms are readable.
  NATO's edition corrected, and two sources no chart uses removed.
- Gas flows no longer include the gas day in progress, whose partial total
  looked like a sudden drop.
- Links in a chart's source line are readable in dark mode.
- ENTSOG is asked for gas flows every six hours instead of every 30 minutes, and
  its charts and downloads now carry the citation its terms ask for, with the
  extraction date and link.
- After a failure, ENTSOG and Energy-Charts are left alone for three hours.
- Every dataset description now states its licence, using the publisher's own
  terms where they have been checked and the Sources table otherwise.
- Sources table corrected: SIPRI's figures stay under SIPRI's terms, not CC BY.
  UNHCR and the Council of the EU added.
- Electricity prices for 12 countries removed: Energy-Charts licenses them for
  private and internal use only. Stored prices for them are deleted on the next
  fetch, and each reply's licence is now checked before its prices are kept.
- Price requests slowed to the Energy-Charts limit of two a minute.
- Security: a source's access key can no longer appear in the error text at
  `/api/health/sources`.
- One country that times out no longer stops the electricity price update.
- Security: text from outside sources, such as news headlines, is now escaped
  before it goes into the page, and only `http` and `https` links are followed.
  A crafted headline could have added markup to the page. The content security
  policy already stopped it from running scripts.
- `/api/metrics` and `/api/events` now cap `limit` at 5000 and 500 rows.
- Each topic now has its own page, such as `/energy/` and `/accession/`, with
  the same live charts, so search engines can list them separately. They are
  built from `web/index.html` by `tools/build_seo.py` and listed in
  `sitemap-topics.xml`.
- Clearer home page title and description, and larger icons.
- A flag image that fails to load is hidden again; the security policy had been
  blocking the handler.
- Newer test tools: pytest 9.2, ruff 0.17, bandit 1.9 and httpx 0.29, and the
  current GitHub Actions.
- Accessibility, meeting WCAG 2.2 AA by our own assessment: a data table under every chart, chart
  toolbars and legends that work from the keyboard, a pause button for moving
  maps, a skip link, real headings on panels and stronger text contrast.
- Tab now reaches every section in the menu, and a series switched off in a
  chart's legend is struck out instead of faded.
- Chart labels shown on hover stay while pointed at and close with Escape.
- On phones the section menu has its own row.
- Browsers now check for a new version of the page on every visit.
- New charts: Russian LNG arriving in the EU each month, and Ukrainians hosted
  per 1,000 residents.
- EU accession chapters brought up to 23 December 2026, with Türkiye corrected
  to 16 opened and 1 closed, milestones up to date, and UN casualty figures for
  November. The accession panel flags itself after 45 days
  without a check.
- Added the Serbian presidential election of 27 December 2026, the Swiss votes
  of 28 February 2027, the Slovak referendum of 4 July 2026, and the end of
  Canada-EU Digital Trade Agreement negotiations.
- New two-tone colour icons.
- Updated nginx to 1.30 and Alpine to 3.24, because the old versions no longer
  get security fixes, along with plotly.py 7.2, plotly.js 4.4, uvicorn 0.58 and
  psycopg2 2.9.13. Rebuild the images to pick these up.
- Long source names no longer push the page sideways on phones.

## 1.0.0 (2026-12-22)

First public version of the code behind <https://eudataproject.com>.

- Fetchers for the data sources listed in the README, a FastAPI service, and a
  static dashboard served by nginx, run together with Docker Compose.
- Automated tests, linting and a security scan on every change.
- API reference in `docs/API.md`.
- HSTS and a `security.txt` file, with security headers on every response.
