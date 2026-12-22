# Changelog

## 1.0.0 (unreleased)

First public version of the code behind <https://eudataproject.com>.

- Fetchers for the data sources listed in the README, a FastAPI service, and a
  static dashboard served by nginx, run together with Docker Compose.
- Automated tests, linting and a security scan on every change.
- HSTS and a `security.txt` file, with security headers on every response.
