"""EU liquefied natural gas (LNG) imports by month: from Russia, and in total.

Kept by hand from Bruegel's "European natural gas imports" dataset
(https://www.bruegel.org/dataset/european-natural-gas-imports, figure 4,
"EU LNG monthly imports by region of origin", based on Bloomberg). Bruegel lets
anyone reuse and redistribute the data with credit. The site behind its charts
asks automated programs to stay away (robots.txt), so this is a CSV you add a
row to each month, not a scraper.

WHY NOT EUROSTAT: nrg_ti_gasm has monthly imports by partner and is free to
collect, but its monthly split for France shows zero from Russia (and from the
US) in every month since 2021, with far more from Algeria than the annual table
does. The annual table, nrg_ti_gas, shows France buying 7.4 bcm of Russian LNG
in 2024. The reason for the difference is not known. For July to September 2026
the monthly EU total is about 1.0 bcm against Bruegel's 3.0 bcm.

Bruegel revises recent months, so check the last few rows when adding one.

Data file: fetcher/data/eu_lng_imports.csv
Columns:   month,russia_mcm,all_lng_mcm   (million cubic metres)
"""
from __future__ import annotations

import calendar
import csv
import datetime as dt
import os

from common import Skipped, commit, db_conn, get_logger, upsert_metric

log = get_logger("fetch_lng")

CSV_PATH = os.path.join(os.path.dirname(__file__), "data", "eu_lng_imports.csv")
METRICS = {"russia_mcm": "eu_lng_russia_mcm", "all_lng_mcm": "eu_lng_total_mcm"}


def run():
    if not os.path.exists(CSV_PATH):
        raise Skipped(f"no CSV at {CSV_PATH}")
    count = 0
    with db_conn() as conn, open(CSV_PATH, newline="", encoding="utf-8") as f:
        cur = conn.cursor()
        for row in csv.DictReader(f):
            year, month = (int(x) for x in row["month"].split("-"))
            for column, metric in METRICS.items():
                upsert_metric(
                    cur, source="bruegel-lng", category="energy", metric_name=metric,
                    country="EU27_2020",
                    period_start=dt.date(year, month, 1),
                    period_end=dt.date(year, month, calendar.monthrange(year, month)[1]),
                    value=float(row[column]), unit="million_m3",
                    metadata={"dataset": "Bruegel, European natural gas imports"},
                )
                count += 1
            total = float(row["all_lng_mcm"])
            if total > 0:
                upsert_metric(
                    cur, source="bruegel-lng", category="energy", metric_name="eu_lng_russia_share",
                    country="EU27_2020",
                    period_start=dt.date(year, month, 1),
                    period_end=dt.date(year, month, calendar.monthrange(year, month)[1]),
                    value=round(100 * float(row["russia_mcm"]) / total, 1), unit="percent",
                    metadata={"dataset": "Bruegel, European natural gas imports", "derived": True},
                )
        commit(conn)
    log.info("upserted %d LNG import rows", count)


if __name__ == "__main__":
    run()
