# Changelog

## Unreleased

- Accessibility, aiming for WCAG 2.2 AA: a data table under every chart, chart
  toolbars and legends that work from the keyboard, a pause button for moving
  maps, a skip link, real headings on panels and stronger text contrast.
- Long source names no longer push the page sideways on phones.

## 1.0.0 (2026-12-22)

First public version of the code behind <https://eudataproject.com>.

- Fetchers for the data sources listed in the README, a FastAPI service, and a
  static dashboard served by nginx, run together with Docker Compose.
- Automated tests, linting and a security scan on every change.
- API reference in `docs/API.md`.
- HSTS and a `security.txt` file, with security headers on every response.
