"""European gas storage — AGSI+ (Gas Infrastructure Europe).

The only genuinely daily, automated series on this dashboard besides the air
raid alerts. Storage operators report the gas held in every EU underground
site each day; AGSI+ publishes the aggregate as a fill percentage and an
energy volume in TWh, with roughly a one-day lag.

Needs a free API key: register at https://agsi.gie.eu/account. Without one
this is a no-op and the rest of the project runs normally.

ATTRIBUTION IS MANDATORY. GIE's terms allow the data to be reused or
repackaged freely, but require a clear indication of GIE as the source. The
panel captions and the sources table both carry it; keep them if you change
anything here.

API SHAPE (verify against https://agsi.gie.eu/api before trusting this):
  GET https://agsi.gie.eu/api?country=DE&from=2026-01-01&to=2026-09-18&size=300
  header: x-key: <APIKEY>
  -> {"last_page": N, "data": [{"gasDayStart", "full", "gasInStorage",
                                 "injection", "withdrawal", "trend", ...}]}

The aggregate code for the EU as a whole is the one thing most likely to
differ from what is assumed here — AGSI has used both a region parameter and
an "eu" country code at different times. AGSI_EU_CODE is therefore settable
from the environment rather than hard-coded.
"""
from __future__ import annotations

import datetime as dt
import os
import time

import requests

from common import Skipped, commit, db_conn, get_logger, upsert_metric

log = get_logger("fetch_agsi")

ENDPOINT = "https://agsi.gie.eu/api"
EU_CODE = os.environ.get("AGSI_EU_CODE", "eu")

# EU member states with underground storage, plus Ukraine — whose storage is
# both the largest in Europe and a recurring security story in its own right.
COUNTRIES = ["AT", "BE", "BG", "HR", "CZ", "DK", "FR", "DE", "HU", "IT",
             "LV", "NL", "PL", "PT", "RO", "SK", "ES", "SE", "UA"]

DAYS_BACK = int(os.environ.get("AGSI_DAYS_BACK", "400"))
SLEEP = 1.2   # be polite; the API is free and shared


def _get(params, key):
    resp = requests.get(ENDPOINT, params=params, headers={"x-key": key}, timeout=40)
    if resp.status_code == 401:
        raise RuntimeError("AGSI rejected the API key (401)")
    resp.raise_for_status()
    return resp.json()


def _num(value):
    """AGSI returns numbers as strings, and '-' where a figure is absent."""
    if value in (None, "", "-"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def fetch_country(cur, code, key, store_as=None) -> int:
    since = (dt.date.today() - dt.timedelta(days=DAYS_BACK)).isoformat()
    params = {"from": since, "to": dt.date.today().isoformat(), "size": 300}
    # AGSI+ exposes the Europe-wide aggregate as type=eu, not as a country;
    # country=eu returns nothing, which left the EU panels empty.
    if code.lower() in ("eu", "ne", "ai"):
        params["type"] = code.lower()
    else:
        params["country"] = code
    page, written = 1, 0
    while True:
        params["page"] = page
        payload = _get(params, key)
        rows = payload.get("data") or []
        for r in rows:
            day = r.get("gasDayStart")
            if not day:
                continue
            try:
                d = dt.date.fromisoformat(day[:10])
            except ValueError:
                continue

            series = {
                "gas_storage_full_pct": _num(r.get("full")),
                "gas_in_storage_twh": _num(r.get("gasInStorage")),
                "gas_injection_gwh": _num(r.get("injection")),
                "gas_withdrawal_gwh": _num(r.get("withdrawal")),
            }
            units = {"gas_storage_full_pct": "percent",
                      "gas_in_storage_twh": "TWh",
                      "gas_injection_gwh": "GWh_per_day",
                      "gas_withdrawal_gwh": "GWh_per_day"}
            for metric, value in series.items():
                if value is None:
                    continue
                upsert_metric(
                    cur, source="gie-agsi", category="energy", metric_name=metric,
                    country=(store_as if store_as is not None else code),
                    period_start=d, period_end=d, value=value, unit=units[metric],
                    metadata={"source_note": "GIE AGSI+"},
                )
                written += 1

        last = payload.get("last_page") or 1
        if page >= last:
            break
        page += 1
        time.sleep(SLEEP)
    return written


def run():
    key = os.environ.get("AGSI_API_KEY")
    if not key:
        raise Skipped("AGSI_API_KEY not set")

    with db_conn() as conn:
        cur = conn.cursor()
        total = 0

        # EU aggregate stored with country NULL, matching the convention the
        # rest of the schema uses for Europe-wide figures.
        try:
            total += fetch_country(cur, EU_CODE, key, store_as=None)
            commit(conn)
            log.info("EU aggregate fetched")
        except Exception:
            log.exception("EU aggregate failed (check AGSI_EU_CODE=%r) — "
                           "continuing with individual countries", EU_CODE)

        for code in COUNTRIES:
            try:
                total += fetch_country(cur, code, key)
                commit(conn)
            except Exception:
                log.exception("failed for %s", code)
            time.sleep(SLEEP)

        log.info("upserted %d gas storage rows", total)


def check():
    """Validate the key and the EU aggregate code without writing anything.

    Worth running once before deploying, because two things here can only be
    confirmed against the live API: whether the key is accepted, and whether
    AGSI_EU_CODE actually returns the Europe-wide aggregate. If countries
    populate but the EU panels stay empty, that second one is the cause.

        docker compose run --rm fetcher python fetch_agsi.py --check
    """
    key = os.environ.get("AGSI_API_KEY")
    if not key:
        print("FAIL  AGSI_API_KEY is not set")
        return 1

    since = (dt.date.today() - dt.timedelta(days=7)).isoformat()
    today = dt.date.today().isoformat()

    print(f"Checking AGSI+ with key ...{key[-4:]}")
    try:
        payload = _get({"type": EU_CODE.lower(), "from": since, "to": today, "size": 10}, key)
    except Exception as err:
        print(f"FAIL  request failed: {err}")
        print("      401 means the key is wrong. Anything else is usually network.")
        return 1

    rows = payload.get("data") or []
    if not rows:
        print(f"WARN  key accepted, but AGSI_EU_CODE={EU_CODE!r} returned no rows.")
        print("      The EU panels will stay empty while individual countries populate.")
        print("      Check https://agsi.gie.eu/api for the current aggregate parameter")
        print("      and set AGSI_EU_CODE in .env to match.")
    else:
        latest = rows[0]
        print(f"OK    EU aggregate works ({EU_CODE!r})")
        print(f"      latest gas day {latest.get('gasDayStart')}: "
              f"{latest.get('full')}% full, {latest.get('gasInStorage')} TWh")

    try:
        de = _get({"country": "DE", "from": since, "to": today, "size": 5}, key)
        n = len(de.get("data") or [])
        print(f"OK    per-country works (DE returned {n} row(s))")
    except Exception as err:
        print(f"WARN  per-country request failed: {err}")

    print()
    print("Remember: GIE require attribution as the data source. The panel")
    print("captions and the Sources tab carry it — keep them.")
    return 0


if __name__ == "__main__":
    import sys
    if "--check" in sys.argv:
        raise SystemExit(check())
    run()
