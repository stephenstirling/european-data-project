"""European day-ahead electricity prices — Energy-Charts (Fraunhofer ISE).

Energy-Charts republishes day-ahead auction prices per bidding zone, keyless.
THE LICENCE DIFFERS BY ZONE. Some are CC BY 4.0 (from the Bundesnetzagentur /
SMARD.de, credited in the panel source line and the Sources table). All others
are for private and internal use only, so they must not be shown or stored
here. ZONES lists open zones only, and every reply's license_info is checked
before its prices are kept. Do not add a zone without checking that field.

  https://api.energy-charts.info/price?bzn=DE-LU&start=2026-10-01&end=2026-10-31
  -> {"unix_seconds": [...], "price": [...], "unit": "EUR / MWh", "license_info": ...}

Prices arrive at 15-minute (older data hourly) resolution. This stores one daily
average per country per local (Europe/Brussels) day.

Metric (category 'energy', source 'energy-charts', unit EUR/MWh):
  power_dayahead_eur_mwh   mean day-ahead price, country = ISO alpha-2 of the zone.
Countries with several zones (Italy, Denmark, Norway, Sweden) use one named
zone, listed in ZONES, so a country's number is that zone's, not a national mean.

The API allows two price requests a minute per address, so
this spaces its requests, backs off on 429, and fetches each country only when its newest stored
day is before today. Days after
today are not stored, so "latest" always means a day that has happened.

Zone codes were checked against the live API on 2026-10-31 (one, North
Macedonia's, does not exist and is not listed). A zone the API rejects later is
skipped with a log line rather than failing the run. So is a zone whose request
times out or errors; after three of those in a row the run stops, since the
service is probably down, and the next run picks up the countries still missing.
"""
from __future__ import annotations

import datetime as dt
import statistics
import time
from collections import defaultdict
from zoneinfo import ZoneInfo

import requests

from common import Skipped, commit, db_conn, get_logger, upsert_metric

log = get_logger("fetch_power")

BASE = "https://api.energy-charts.info/price"
DAYS = 60
GAP_S = 31          # pause between zones: the limit is two a minute
RETRY_WAIT_S = 70   # after a 429, unless the reply asks for longer
MAX_WAIT_S = 300
OPEN_LICENCE = "CC BY"
MAX_FAILURES = 3    # in a row, before treating the service as down
TZ = ZoneInfo("Europe/Brussels")

# country -> bidding zone code
ZONES = {
    "AT": "AT", "BE": "BE", "CZ": "CZ", "DE": "DE-LU", "DK": "DK1", "FR": "FR",
    "HU": "HU", "IT": "IT-North", "NL": "NL", "NO": "NO2", "PL": "PL", "SE": "SE4",
    "SI": "SI",
}


def _daily_means(js: dict) -> dict[dt.date, float]:
    ts, px = js.get("unix_seconds") or [], js.get("price") or []
    by_day = defaultdict(list)
    for t, p in zip(ts, px):
        if p is None:
            continue
        by_day[dt.datetime.fromtimestamp(t, TZ).date()].append(float(p))
    # A day counts only if most of it is there: 80+ quarter-hours or 20+ hours.
    out = {}
    for day, vals in by_day.items():
        if len(vals) >= 80 or (20 <= len(vals) <= 25):
            out[day] = statistics.fmean(vals)
    return out


def _get(zone: str, start: dt.date, end: dt.date):
    for attempt in range(3):
        resp = requests.get(BASE, params={"bzn": zone, "start": start.isoformat(),
                                          "end": end.isoformat()}, timeout=60,
                            headers={"User-Agent": "european-data-project/1.0"})
        if resp.status_code == 429:
            asked = resp.headers.get("Retry-After", "")
            wait = min(max(RETRY_WAIT_S, int(asked) if asked.isdigit() else 0), MAX_WAIT_S)
            log.info("429 for %s, waiting %ds", zone, wait)
            time.sleep(wait)
            continue
        if resp.status_code == 400:
            log.warning("zone %s rejected by the API: %s", zone, resp.text[:100])
            return None
        resp.raise_for_status()
        return resp.json()
    log.warning("zone %s still rate-limited after retries, skipped", zone)
    return None


def _newest_by_country(cur) -> dict:
    cur.execute("SELECT country, max(period_start) FROM metrics "
                "WHERE source = 'energy-charts' GROUP BY country")
    return dict(cur.fetchall())


def _remove(cur, keep) -> None:
    """Delete stored prices for every country not in keep."""
    cur.execute("DELETE FROM metrics WHERE source = 'energy-charts' AND NOT (country = ANY(%s))",
                (list(keep),))
    if cur.rowcount:
        log.info("removed %d stored prices that are not openly licensed", cur.rowcount)


def run():
    today = dt.date.today()
    written, failures, last_error = 0, 0, None
    with db_conn() as conn:
        cur = conn.cursor()
        _remove(cur, ZONES)
        commit(conn)
        # Day-ahead prices for a day are all published the day before, so a
        # country needs fetching only when its newest stored day is before today.
        # Judged per country, so a run cut short (restart, or a zone that stayed
        # rate-limited) is finished by the next run instead of waiting a day.
        newest = _newest_by_country(cur)
        todo = [(c, z) for c, z in ZONES.items() if (newest.get(c) or dt.date.min) < today]
        if not todo:
            log.info("no new day-ahead prices due yet")
            return
        for country, zone in todo:
            try:
                js = _get(zone, today - dt.timedelta(days=DAYS), today)
            except (requests.RequestException, ValueError) as err:
                failures, last_error = failures + 1, err
                log.warning("zone %s failed (%s)", zone, err)
                if failures >= MAX_FAILURES:
                    log.warning("%d failures in a row, leaving the rest for the next run", failures)
                    break
                time.sleep(GAP_S)
                continue
            failures = 0
            if js and OPEN_LICENCE not in str(js.get("license_info", "")):
                log.warning("zone %s is not openly licensed (%s), prices not kept",
                            zone, str(js.get("license_info"))[:120])
                js = None
            if js:
                for day, mean in _daily_means(js).items():
                    if day > today:
                        continue
                    upsert_metric(cur, source="energy-charts", category="energy",
                                  metric_name="power_dayahead_eur_mwh", country=country,
                                  period_start=day, period_end=day, value=round(mean, 2),
                                  unit="EUR/MWh", metadata={"zone": zone})
                    written += 1
                commit(conn)
            time.sleep(GAP_S)
    if not written and last_error:
        raise last_error    # nothing worked, so report the source as failing
    if not written:
        raise Skipped("Energy-Charts returned no prices (rate-limited or changed)")
    log.info("upserted %d day-ahead price values", written)


if __name__ == "__main__":
    run()
