"""Caspian gas into Europe — ENTSOG Transparency Platform, border points.

ENTSOG publishes the physical flow at every EU interconnection point each gas
day, keyless, with about a day's lag. This takes the three borders where gas
from the Caspian (and, for Strandzha, TurkStream) physically enters the EU:

  kipoi        Kipoi, Türkiye to Greece. TANAP gas passing onto TAP.
               ENTSOG point ITP-00274, TAP's entry (operator AL-TSO-0001).
  strandzha    Strandzha, Türkiye to Bulgaria. TurkStream gas. Two ENTSOG points
               (ITP-00041 and ITP-00549) at the same crossing, summed.
  melendugno   Melendugno, Albania/TAP to Italy. TAP gas reaching Italy. The
               TAP-side exit (ITP-00008, AL-TSO-0001) is used so flow and
               capacity come from the same operator.

WHAT A READING IS: gas physically passing a point on a gas day, not who
supplied a country. Swaps and contracts can differ. Azerbaijani gas can only
be read where it crosses an EU border: ENTSOG does not cover Azerbaijan,
Georgia or Türkiye's own network.

Metrics (category 'energy', source 'entsog', unit GWh/d, one row per gas day):
  entsog_flow_gwh_<point>   physical flow, country = ISO alpha-2 of the EU side
  entsog_cap_gwh_<point>    technical capacity ("Firm Technical"), published
                            sparsely (monthly or seasonal), so the API reads
                            the latest value on or before the flow day.

API: https://transparency.entsog.eu/api/v1/operationaldatas
  ?pointKey=ITP-00274&indicator=Physical%20Flow&periodType=day&from=..&to=..
Kept verified against the live API on 2026-10-30. The platform can take a
minute or more to answer, hence the long timeout.
"""
from __future__ import annotations

import datetime as dt
import os
import time
from zoneinfo import ZoneInfo

import requests

from common import commit, db_conn, get_logger, upsert_metric

log = get_logger("fetch_entsog")

BASE = os.environ.get("ENTSOG_BASE", "https://transparency.entsog.eu/api/v1")
FLOW_DAYS = int(os.environ.get("ENTSOG_FLOW_DAYS", "60"))
CAP_DAYS = int(os.environ.get("ENTSOG_CAP_DAYS", "400"))

# point -> (country of the EU side, [(ENTSOG pointKey, direction, operatorKey)])
POINTS = {
    "kipoi": ("GR", [("ITP-00274", "entry", "AL-TSO-0001")]),
    "strandzha": ("BG", [("ITP-00549", "entry", "BG-TSO-0001"),
                         ("ITP-00041", "entry", "BG-TSO-0001")]),
    "melendugno": ("IT", [("ITP-00008", "exit", "AL-TSO-0001")]),
}


# Since mid-December 2026 the platform answers this fetcher with 503 while the
# same queries succeed from a browser on the same network, so requests now
# carry a conventional browser-style User-Agent and an Accept header, and a
# 5xx is retried with a pause before giving up.
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; european-data-project/1.0; +https://eudataproject.com)",
    "Accept": "application/json",
}
RETRIES = 2


def _get(point_key: str, indicator: str, start: dt.date, end: dt.date) -> list[dict]:
    for attempt in range(1, RETRIES + 1):
        resp = requests.get(
            f"{BASE}/operationaldatas",
            params={"pointKey": point_key, "indicator": indicator, "periodType": "day",
                    "from": start.isoformat(), "to": end.isoformat(),
                    "timezone": "CET", "limit": 5000},
            timeout=180, headers=HEADERS)
        if resp.status_code < 500 or attempt == RETRIES:
            break
        log.warning("ENTSOG %s %s: HTTP %s, retrying (%d/%d)",
                    point_key, indicator, resp.status_code, attempt, RETRIES)
        time.sleep(15)
    resp.raise_for_status()
    return resp.json().get("operationaldatas", [])


def _series(rows: list[dict], direction: str, operator: str) -> dict[dt.date, tuple[float, str]]:
    out = {}
    for r in rows:
        if r.get("directionKey") != direction or r.get("operatorKey") != operator:
            continue
        v = r.get("value")
        if v in ("", None):
            continue
        out[dt.date.fromisoformat(r["periodFrom"][:10])] = (float(v) / 1e6, r.get("flowStatus") or "")
    return out


def last_full_gas_day(now: dt.datetime) -> dt.date:
    """The newest gas day that has ended. A gas day runs from 06:00 to 06:00
    Central European time. ENTSOG publishes a running total for the day in
    progress, which reads like a sudden drop in flow, so it is not stored."""
    local = now.astimezone(ZoneInfo("Europe/Brussels"))
    return local.date() - dt.timedelta(days=1 if local.hour >= 6 else 2)


def run():
    today = dt.date.today()
    newest = last_full_gas_day(dt.datetime.now(dt.timezone.utc))
    written = 0
    failed: list[str] = []
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM metrics WHERE source = 'entsog' AND period_start > %s "
                    "AND metric_name LIKE 'entsog_flow_%%'", (newest,))
        for name, (country, parts) in POINTS.items():
            for indicator, metric, days in (
                    ("Physical Flow", f"entsog_flow_gwh_{name}", FLOW_DAYS),
                    ("Firm Technical", f"entsog_cap_gwh_{name}", CAP_DAYS)):
                total: dict[dt.date, float] = {}
                status: dict[dt.date, str] = {}
                for key, direction, operator in parts:
                    try:
                        rows = _get(key, indicator, today - dt.timedelta(days=days), today)
                    except requests.RequestException as err:
                        # One point failing should not lose the other two.
                        log.error("ENTSOG %s %s failed: %s", key, indicator, str(err).split("?")[0])
                        failed.append(f"{key} {indicator}")
                        total = {}      # a partial sum would understate the point
                        break
                    for day, (val, st) in _series(rows, direction, operator).items():
                        total[day] = total.get(day, 0.0) + val
                        status[day] = st
                for day, val in total.items():
                    if indicator == "Physical Flow" and day > newest:
                        continue
                    upsert_metric(
                        cur, source="entsog", category="energy", metric_name=metric,
                        country=country, period_start=day, period_end=day,
                        value=round(val, 3), unit="GWh/d",
                        metadata={"flow_status": status.get(day, ""),
                                  "points": [p[0] for p in parts]})
                    written += 1
        commit(conn)
    if not written:
        raise RuntimeError(f"ENTSOG returned nothing; failed: {', '.join(failed) or 'none'}")
    log.info("upserted %d ENTSOG border-point values%s", written,
             f" ({len(failed)} request(s) failed: {', '.join(failed)})" if failed else "")


if __name__ == "__main__":
    run()
