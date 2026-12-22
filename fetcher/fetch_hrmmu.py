"""UN Human Rights Monitoring Mission in Ukraine (HRMMU) — civilian casualties.

HRMMU publishes monthly "Protection of Civilians in Armed Conflict" updates
with verified civilian killed/injured figures. These are the most
authoritative civilian-harm numbers available for the war.

There is NO API. Reports are published as web pages and PDFs at
https://ukraine.ohchr.org/en/reports/protection-of-civilians, typically around
the middle of the following month. Scraping them is fragile (the numbers sit
in prose, and the phrasing changes), so this is a CSV loader instead: the file
below ships with figures already entered, and you add a row each month when
HRMMU publishes.

IMPORTANT CAVEAT, which the dashboard also shows to readers: HRMMU figures are
VERIFIED minimums, not estimates of the true toll. HRMMU states the actual
figures are likely considerably higher, since verification lags and access to
occupied areas is limited. Do not present these as a complete count.

Data file: fetcher/data/hrmmu_civilian_casualties.csv
Columns:   month,killed,injured,source_url
"""
from __future__ import annotations

import csv
import datetime as dt
import os

from common import Skipped, commit, db_conn, get_logger, upsert_metric

log = get_logger("fetch_hrmmu")

CSV_PATH = os.environ.get(
    "HRMMU_CSV_PATH",
    os.path.join(os.path.dirname(__file__), "data", "hrmmu_civilian_casualties.csv"),
)


def run():
    if not os.path.exists(CSV_PATH):
        log.warning("No HRMMU CSV at %s — skipping.", CSV_PATH)
        raise Skipped(f"no CSV at {CSV_PATH}")

    with db_conn() as conn:
        cur = conn.cursor()
        count = 0
        with open(CSV_PATH, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                month = row.get("month", "").strip()
                if not month:
                    continue
                try:
                    year, mon = (int(x) for x in month.split("-"))
                    start = dt.date(year, mon, 1)
                    end = (dt.date(year + (mon == 12), (mon % 12) + 1, 1)
                           - dt.timedelta(days=1))
                except ValueError:
                    log.warning("skipping unparseable month: %r", month)
                    continue

                for field, metric in (("killed", "civilians_killed"),
                                       ("injured", "civilians_injured")):
                    raw = (row.get(field) or "").strip()
                    if not raw:
                        continue
                    upsert_metric(
                        cur,
                        source="hrmmu",
                        category="ukraine",
                        metric_name=metric,
                        country="UA",
                        period_start=start,
                        period_end=end,
                        value=float(raw),
                        unit="count",
                        metadata={"note": "verified minimum; actual toll likely higher",
                                  "source_url": row.get("source_url")},
                    )
                    count += 1
        commit(conn)
    log.info("upserted %d HRMMU casualty rows", count)


if __name__ == "__main__":
    run()
