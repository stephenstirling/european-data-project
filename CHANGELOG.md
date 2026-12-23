# Changelog

## Unreleased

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
