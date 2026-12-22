"""Military expenditure — SIPRI, via Our World in Data.

SIPRI's Military Expenditure Database is the standard cross-country source and,
unlike NATO's PDFs, is current to the year just ended (2025 as of this writing).
SIPRI itself only offers a spreadsheet download, so this reads Our World in
Data's CSV of the same series, which is stable and keyless.

Licence: OWID republishes under CC BY, but data from third parties such as
SIPRI keeps the original provider's terms and must be cited. The panel
captions credit SIPRI and OWID; keep them if you change anything here.

CSV SHAPE (verified 2026-10-22):
  Entity,Code,Year,Military expenditure (% of GDP),World region according to OWID
  Poland,POL,2025,4.4969378,Europe

Metrics stored (category 'defense', country = ISO 3166 alpha-2):
  sipri_milex_pct_gdp    military expenditure as a share of GDP (%)
  sipri_gap_to_35_pp     NATO members only: percentage points of GDP still to go
                         to reach the 3.5% core-defence target agreed in 2025,
                         floored at zero. Zero is written for members already at
                         or above 3.5%, so a stale earlier gap never lingers.
SIPRI's definition counts more than NATO's (e.g. paramilitary forces) and uses
its own GDP source, so these figures will not match the NATO series exactly.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import os

import requests

from common import Skipped, commit, db_conn, get_logger, upsert_metric

log = get_logger("fetch_sipri")

URL = os.environ.get(
    "SIPRI_CSV_URL",
    "https://ourworldindata.org/grapher/military-spending-as-a-share-of-gdp-sipri.csv"
    "?v=1&csvType=full&useColumnShortNames=false")
FIRST_YEAR = int(os.environ.get("SIPRI_FIRST_YEAR", "2000"))

# ISO3 -> ISO2 for the countries this dashboard follows: NATO, the wider
# European security picture, and Russia. Ukraine is left out on purpose: at about
# 40% of GDP it would flatten every other bar and line.
ISO3_TO_ISO2 = {
    "ALB": "AL", "BEL": "BE", "BGR": "BG", "CAN": "CA", "HRV": "HR", "CZE": "CZ",
    "DNK": "DK", "EST": "EE", "FIN": "FI", "FRA": "FR", "DEU": "DE", "GRC": "GR",
    "HUN": "HU", "ISL": "IS", "ITA": "IT", "LVA": "LV", "LTU": "LT", "LUX": "LU",
    "MNE": "ME", "NLD": "NL", "MKD": "MK", "NOR": "NO", "POL": "PL", "PRT": "PT",
    "ROU": "RO", "SVK": "SK", "SVN": "SI", "ESP": "ES", "SWE": "SE", "TUR": "TR",
    "GBR": "GB", "USA": "US", "RUS": "RU", "BLR": "BY", "MDA": "MD",
    "GEO": "GE", "ARM": "AM", "AZE": "AZ", "SRB": "RS", "AUT": "AT", "CHE": "CH",
    "IRL": "IE", "CYP": "CY", "MLT": "MT",
}

# NATO members, ISO alpha-2, for the distance-to-target metric.
NATO_MEMBERS = {
    "AL", "BE", "BG", "CA", "HR", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IS",
    "IT", "LV", "LT", "LU", "ME", "NL", "MK", "NO", "PL", "PT", "RO", "SK", "SI", "ES",
    "SE", "TR", "GB", "US",
}
TARGET_PCT = 3.5


def run():
    resp = requests.get(URL, timeout=60, headers={"User-Agent": "european-data-project/1.0"})
    resp.raise_for_status()
    reader = csv.DictReader(io.StringIO(resp.text))
    value_col = next((c for c in reader.fieldnames if "% of GDP" in c), None)
    if not value_col or "Code" not in reader.fieldnames or "Year" not in reader.fieldnames:
        raise RuntimeError(f"unexpected SIPRI/OWID CSV columns: {reader.fieldnames}")

    written = 0
    with db_conn() as conn:
        cur = conn.cursor()
        for row in reader:
            code = ISO3_TO_ISO2.get((row.get("Code") or "").strip())
            raw = (row.get(value_col) or "").strip()
            if not code or not raw:
                continue
            year = int(row["Year"])
            if year < FIRST_YEAR:
                continue
            upsert_metric(
                cur, source="sipri", category="defense",
                metric_name="sipri_milex_pct_gdp", country=code,
                period_start=dt.date(year, 1, 1), period_end=dt.date(year, 12, 31),
                value=float(raw), unit="percent_of_gdp",
                metadata={"source_note": "SIPRI Military Expenditure Database via Our World in Data"},
            )
            written += 1
            if code in NATO_MEMBERS:
                upsert_metric(
                    cur, source="sipri", category="defense",
                    metric_name="sipri_gap_to_35_pp", country=code,
                    period_start=dt.date(year, 1, 1), period_end=dt.date(year, 12, 31),
                    value=round(max(0.0, TARGET_PCT - float(raw)), 2), unit="percentage_points",
                    metadata={"target_pct_gdp": TARGET_PCT},
                )
        commit(conn)
    if not written:
        raise Skipped("SIPRI CSV had no rows for the tracked countries")
    log.info("upserted %d SIPRI military expenditure points", written)


if __name__ == "__main__":
    run()
