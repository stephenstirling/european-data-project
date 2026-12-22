"""EuRepoC (European Repository of Cyber Incidents) loader.

EuRepoC's live API requires requesting a token from them directly (see
https://eurepoc.eu — contact them for API access). Without a token, they
still publish a full, freely downloadable dataset (CSV/XLSX/JSON) that is
updated periodically, currently via Zenodo: https://zenodo.org/records/14965395

So this script is a *loader*, not a live fetcher: download their CSV export
by hand every so often, drop it at fetcher/data/eurepoc_incidents.csv, and
run this script (or wire it into run_all.py once you're happy with it).

The CSV's exact column names are defined by EuRepoC's codebook, which can
change between releases: https://eurepoc.eu/methodology
Run this once, look at the printed column list, and fill in COLUMN_MAP below
before trusting the output. Left as an explicit step on purpose rather than
guessing column names that might silently map to the wrong field.
"""
from __future__ import annotations

import csv
import datetime as dt
import os
import sys

from common import Skipped, commit, db_conn, get_logger, upsert_event

log = get_logger("fetch_eurepoc")

CSV_PATH = os.environ.get("EUREPOC_CSV_PATH", os.path.join(os.path.dirname(__file__), "data", "eurepoc_incidents.csv"))

# TODO: after downloading the CSV, run this file once with --inspect, then
# fill these in with the *actual* column names EuRepoC used in your export.
COLUMN_MAP = {
    "id": "ID",
    "date": "Start",
    "title": "Name",
    "description": "Description",
    "country": "Receiver Country",
    "incident_type": "Type of Incident",
}


def inspect(path: str) -> None:
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
    print(f"{len(header)} columns found in {path}:")
    for col in header:
        print(f"  - {col!r}")
    print("\nUpdate COLUMN_MAP at the top of fetch_eurepoc.py to match, then re-run without --inspect.")


def run():
    if not os.path.exists(CSV_PATH):
        log.warning("No EuRepoC CSV found at %s — skipping. Download one from "
                     "https://eurepoc.eu and set EUREPOC_CSV_PATH, or leave this "
                     "source out for now.", CSV_PATH)
        raise Skipped(f"no CSV at {CSV_PATH}")

    with db_conn() as conn:
        cur = conn.cursor()
        count = 0
        with open(CSV_PATH, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                try:
                    raw_date = row[COLUMN_MAP["date"]]
                    event_date = dt.datetime.fromisoformat(raw_date[:10]).date()
                except (KeyError, ValueError):
                    continue
                upsert_event(
                    cur,
                    source="eurepoc",
                    category="cyber",
                    external_id=row.get(COLUMN_MAP["id"]),
                    event_date=event_date,
                    title=row.get(COLUMN_MAP["title"]),
                    description=row.get(COLUMN_MAP["description"]),
                    country=row.get(COLUMN_MAP["country"]),
                    url=None,
                    metadata={"incident_type": row.get(COLUMN_MAP["incident_type"])},
                )
                count += 1
        commit(conn)
    log.info("upserted %d cyber incidents from %s", count, CSV_PATH)


if __name__ == "__main__":
    if "--inspect" in sys.argv:
        inspect(CSV_PATH)
    else:
        run()
