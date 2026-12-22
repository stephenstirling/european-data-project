"""ACLED (Armed Conflict Location & Event Data) fetcher.

ACLED has the most precise event-level conflict/ceasefire data of any source
here, but it's not open-anonymous: you need to register for a free account
at https://acleddata.com/register to get an API key, and read their terms
(the data is CC BY-NC — non-commercial, attribution required, so check this
fits a public "European Data Project" site before you rely on it).

The request shape below (key + email as query params against
api.acleddata.com/acled/read) matches ACLED's API Guide as of when this was
written, but ACLED has changed their access flow before — confirm against
the current guide (linked from https://acleddata.com/data/methodology/,
"API Guide") before trusting this, and adjust ACLED_ENDPOINT / auth below
if it's moved.

This script is a no-op until ACLED_API_KEY and ACLED_EMAIL are set — it's
intentionally left out of run_all.py's default list for that reason.
"""
from __future__ import annotations

import datetime as dt
import os

import requests

from common import Skipped, commit, db_conn, get_logger, upsert_event

log = get_logger("fetch_acled")

ACLED_ENDPOINT = "https://api.acleddata.com/acled/read"

# ACLED event_type values relevant to a security dashboard — trim/extend
# after checking the current codebook (linked from the API Guide above).
EVENT_TYPES = ["Battles", "Explosions/Remote violence", "Violence against civilians",
               "Strategic developments"]

EUROPE_REGION = "Europe"  # ACLED's own region grouping; adjust to taste


def run():
    api_key = os.environ.get("ACLED_API_KEY")
    email = os.environ.get("ACLED_EMAIL")
    if not api_key or not email:
        log.info("ACLED_API_KEY / ACLED_EMAIL not set — skipping ACLED (optional source).")
        raise Skipped("ACLED_API_KEY / ACLED_EMAIL not set")

    params = {
        "key": api_key,
        "email": email,
        "region": EUROPE_REGION,
        "event_date": (dt.date.today() - dt.timedelta(days=7)).isoformat(),
        "event_date_where": ">=",
        "limit": 500,
    }
    resp = requests.get(ACLED_ENDPOINT, params=params, timeout=60)
    resp.raise_for_status()
    payload = resp.json()
    records = payload.get("data", [])

    with db_conn() as conn:
        cur = conn.cursor()
        count = 0
        for rec in records:
            try:
                event_date = dt.date.fromisoformat(rec["event_date"])
            except (KeyError, ValueError):
                continue
            upsert_event(
                cur,
                source="acled",
                category="conflict",
                external_id=str(rec.get("event_id_cnty")),
                event_date=event_date,
                title=rec.get("event_type"),
                description=rec.get("notes"),
                country=rec.get("country"),
                latitude=float(rec["latitude"]) if rec.get("latitude") else None,
                longitude=float(rec["longitude"]) if rec.get("longitude") else None,
                severity=float(rec["fatalities"]) if rec.get("fatalities") not in (None, "") else None,
                url=None,
                metadata={"sub_event_type": rec.get("sub_event_type"), "actor1": rec.get("actor1"),
                          "actor2": rec.get("actor2")},
            )
            count += 1
        commit(conn)
    log.info("upserted %d ACLED events", count)


if __name__ == "__main__":
    run()
