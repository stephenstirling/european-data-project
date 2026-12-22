"""UNHCR Refugee Data Finder — refugees from Ukraine, by host country in Europe.

Public API, no key: https://api.unhcr.org/population/v1/population/
One request per year, filtered to country of origin Ukraine, every country of
asylum. UNHCR publishes end-year figures each June, so the newest year is
usually the previous one; a year that is not out yet simply returns nothing.

Two metrics are written, both category "ukraine":
  refugees_from_ukraine          one row per European host country (ISO-2),
                                 period = 31 December of that year
  refugees_from_ukraine_europe   the sum across those hosts, stored with
                                 country NULL so the trend chart can pin it

What "refugees" means here, which the dashboard also shows: people UNHCR counts
as refugees from Ukraine in each country at year end, which in the EU largely
means holders of temporary protection. It is a recorded stock, not arrivals,
and not a count of who is physically present.

Russia is left out on purpose. UNHCR's Russia figure for Ukrainians collapsed
from over a million to a few thousand when the Russian authorities stopped
sharing comparable data, so it does not measure the same thing as the rest and
would mislead in a ranking or a total.
"""
from __future__ import annotations

import datetime as dt

import requests

from common import commit, db_conn, get_logger, upsert_metric

log = get_logger("fetch_unhcr")

API = "https://api.unhcr.org/population/v1/population/"
FIRST_YEAR = 2022  # the full-scale invasion; earlier years are a different story

# European hosts, ISO-3 as UNHCR returns them -> ISO-2 as the dashboard stores.
# Russia deliberately absent (see module docstring).
EUROPE = {
    "AUT": "AT", "BEL": "BE", "BGR": "BG", "HRV": "HR", "CYP": "CY", "CZE": "CZ",
    "DNK": "DK", "EST": "EE", "FIN": "FI", "FRA": "FR", "DEU": "DE", "GRC": "GR",
    "HUN": "HU", "IRL": "IE", "ITA": "IT", "LVA": "LV", "LTU": "LT", "LUX": "LU",
    "MLT": "MT", "NLD": "NL", "POL": "PL", "PRT": "PT", "ROU": "RO", "SVK": "SK",
    "SVN": "SI", "ESP": "ES", "SWE": "SE",
    "GBR": "GB", "NOR": "NO", "CHE": "CH", "ISL": "IS", "LIE": "LI",
    "MDA": "MD", "BLR": "BY", "GEO": "GE", "ARM": "AM", "AZE": "AZ", "TUR": "TR",
    # UNHCR reports Serbia and Kosovo together under SRB.
    "SRB": "RS", "MNE": "ME", "MKD": "MK", "ALB": "AL", "BIH": "BA",
}


def _year(session, year):
    r = session.get(API, params={"limit": 500, "year": year, "coo": "UKR",
                                 "coa_all": "true", "cf_type": "ISO"}, timeout=60)
    r.raise_for_status()
    items = r.json().get("items") or []
    # The API ignores filters it does not recognise and returns everything,
    # so check the year rather than trusting the request.
    return [i for i in items if int(i.get("year") or 0) == year]


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0  # UNHCR uses "-" for "not applicable"


def run():
    session = requests.Session()
    session.headers["User-Agent"] = "european-data-project fetcher"
    this_year = dt.date.today().year
    written = 0
    with db_conn() as conn:
        cur = conn.cursor()
        for year in range(FIRST_YEAR, this_year + 1):
            items = _year(session, year)
            if not items:
                log.info("UNHCR: no end-%d figures yet", year)
                continue
            day = dt.date(year, 12, 31)
            total, hosts = 0.0, 0
            for it in items:
                iso2 = EUROPE.get(it.get("coa_iso") or it.get("coa"))
                if not iso2:
                    continue
                refugees = _num(it.get("refugees"))
                if refugees <= 0:
                    continue
                upsert_metric(cur, source="unhcr", category="ukraine",
                              metric_name="refugees_from_ukraine", country=iso2,
                              period_start=day, period_end=day, value=refugees,
                              unit="people",
                              metadata={"coa_name": it.get("coa_name"), "year": year,
                                        "basis": "end-year stock, UNHCR Refugee Data Finder"})
                total += refugees
                hosts += 1
                written += 1
            # A NULL country never matches the unique key, so the upsert would
            # add a fresh row every run; clear the old one first.
            cur.execute("DELETE FROM metrics WHERE source = 'unhcr' AND category = 'ukraine' "
                        "AND metric_name = 'refugees_from_ukraine_europe' "
                        "AND country IS NULL AND period_start = %s", (day,))
            upsert_metric(cur, source="unhcr", category="ukraine",
                          metric_name="refugees_from_ukraine_europe", country=None,
                          period_start=day, period_end=day, value=total, unit="people",
                          metadata={"hosts": hosts, "year": year,
                                    "excludes": "Russian Federation (not comparable)"})
            written += 1
            log.info("UNHCR end-%d: %d European hosts, %.0f refugees", year, hosts, total)
        commit(conn)
    if not written:
        raise RuntimeError("UNHCR returned no usable rows for any year")
    log.info("upserted %d UNHCR rows", written)
