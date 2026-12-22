"""NATO defence expenditure, from NATO's own annual report.

NATO publishes "Defence Expenditure of NATO Countries" once a year as a PDF.
There is no API, and recent editions are image-only PDFs with no text layer.
data/nato_defence.csv holds the tables from the July 2026 edition ("Defence
Investment of NATO Countries (2014-2026)", data cut-off 3 July 2026; 2025 and
2026 are NATO estimates). They were read from the page images by OCR at 400
and 600 dpi, the two readings compared cell by cell, every disagreement checked
against the page by eye, and the shares of GDP checked against the 2014 and
2026 columns of Table 4 and against Table 6's GDP per capita.

This edition measures "core defence expenditure" in 2021 prices, which is not
the same series as the June 2024 edition (total defence expenditure, 2015
prices), so the whole CSV was replaced rather than extended: never mix rows
from different editions.

Metrics stored, all under category 'defense':
  nato_defence_pct_gdp                    Table 3, share of real GDP (%)
  nato_defence_per_capita_usd             Table 6, constant 2021 US dollars
  nato_equipment_pct                      Table 8a, equipment, % of defence spend
  nato_defence_pct_gdp_change_since_2014  derived: latest year minus 2014, in points
"""
from __future__ import annotations

import csv
import datetime as dt
import os

from common import Skipped, commit, db_conn, get_logger, upsert_metric

log = get_logger("fetch_nato")

CSV_PATH = os.environ.get(
    "NATO_CSV_PATH",
    os.path.join(os.path.dirname(__file__), "data", "nato_defence.csv"))

ISO = {
    "Albania": "AL", "Belgium": "BE", "Bulgaria": "BG", "Canada": "CA",
    "Croatia": "HR", "Czechia": "CZ", "Denmark": "DK", "Estonia": "EE",
    "Finland": "FI", "France": "FR", "Germany": "DE", "Greece": "GR",
    "Hungary": "HU", "Iceland": "IS", "Italy": "IT", "Latvia": "LV",
    "Lithuania": "LT", "Luxembourg": "LU", "Montenegro": "ME",
    "Netherlands": "NL", "North Macedonia": "MK", "Norway": "NO",
    "Poland": "PL", "Portugal": "PT", "Romania": "RO", "Slovak Republic": "SK",
    "Slovenia": "SI", "Spain": "ES", "Sweden": "SE", "Türkiye": "TR",
    "United Kingdom": "GB", "United States": "US",
    # Aggregates carry longer codes on purpose: the country bar charts only
    # draw two-letter codes, so these never appear as a "country".
    "NATO Europe and Canada": "NATOEC", "NATO Total": "NATO",
}

METRICS = {
    "pct_gdp": ("nato_defence_pct_gdp", "percent_of_gdp"),
    "per_capita_usd": ("nato_defence_per_capita_usd", "usd_2021_per_person"),
    "equipment_pct": ("nato_equipment_pct", "percent_of_defence_spend"),
}


def run():
    if not os.path.exists(CSV_PATH):
        raise Skipped(f"no CSV at {CSV_PATH}")

    written = 0
    with db_conn() as conn, open(CSV_PATH, newline="", encoding="utf-8") as f:
        cur = conn.cursor()
        reader = csv.DictReader(f)
        years = [c for c in reader.fieldnames if c.isdigit()]
        pct = {}
        for row in reader:
            code = ISO.get(row["country"].strip())
            spec = METRICS.get(row["metric"].strip())
            if not code or not spec:
                log.warning("skipping row %r / %r", row["country"], row["metric"])
                continue
            metric, unit = spec
            for y in years:
                raw = (row.get(y) or "").strip()
                if not raw:
                    continue
                value = float(raw)
                upsert_metric(
                    cur, source="nato", category="defense", metric_name=metric,
                    country=code, period_start=dt.date(int(y), 1, 1),
                    period_end=dt.date(int(y), 12, 31), value=value, unit=unit,
                    metadata={"source_note": "NATO Defence Investment of NATO Countries (2014-2026), July 2026"},
                )
                written += 1
                if row["metric"] == "pct_gdp":
                    pct.setdefault(code, {})[int(y)] = value

        # Points gained since 2014, stamped on each country's latest year.
        for code, by_year in pct.items():
            if len(code) != 2 or 2014 not in by_year:
                continue
            last = max(by_year)
            upsert_metric(
                cur, source="nato", category="defense",
                metric_name="nato_defence_pct_gdp_change_since_2014", country=code,
                period_start=dt.date(last, 1, 1), period_end=dt.date(last, 12, 31),
                value=round(by_year[last] - by_year[2014], 2), unit="percentage_points",
                metadata={"from_year": 2014, "to_year": last},
            )
            written += 1
        commit(conn)
    log.info("upserted %d NATO defence expenditure points", written)


if __name__ == "__main__":
    run()
