"""Upcoming national elections, from a hand-checked calendar.

There is no free, reliable feed of exact election dates for Europe. The
candidates were each ruled out: PolitPro is a paid licence, Europe Elects sits
behind a bot check, Wikidata's query service times out, and the EU Committee
of the Regions and International IDEA calendars give years or placeholder
dates. So data/elections.csv holds only elections whose date has been called
or is fixed by law, each with a link to the source it was checked against and
the day it was checked. Nothing here is inferred from a term length.

data/elections_recent.csv holds results of national votes already held
(parliamentary, presidential, referendums, and heads of state elected by
parliament) across EU and non-EU Europe, each with a one-line result, turnout
where the source gives it, and a link to that source. Results marked
preliminary in the row should be updated once the final count is out.

TO UPDATE: add or edit rows in data/elections.csv (date, country as ISO
alpha-2, title, url, checked) and restart the fetcher. Past rows age out of the
feed by themselves. Keep a row only if you can point at an official or
news-agency source for the exact day.
"""
from __future__ import annotations

import csv
import datetime as dt
import os

from common import Skipped, commit, db_conn, drop_events_not_in, get_logger, upsert_event

log = get_logger("fetch_elections")

CSV_PATH = os.environ.get(
    "ELECTIONS_CSV_PATH",
    os.path.join(os.path.dirname(__file__), "data", "elections.csv"))
RECENT_CSV_PATH = os.environ.get(
    "ELECTIONS_RECENT_CSV_PATH",
    os.path.join(os.path.dirname(__file__), "data", "elections_recent.csv"))


def run():
    if not os.path.exists(CSV_PATH):
        raise Skipped(f"no CSV at {CSV_PATH}")
    keep = []
    with db_conn() as conn, open(CSV_PATH, newline="", encoding="utf-8") as f:
        cur = conn.cursor()
        for row in csv.DictReader(f):
            day = dt.date.fromisoformat(row["date"].strip())
            country = row["country"].strip().upper()
            title = row["title"].strip()
            keep.append(f"{country}-{day.isoformat()}-{title[:40]}")
            upsert_event(
                cur, source="elections", category="elections",
                external_id=keep[-1],
                event_date=dt.datetime.combine(day, dt.time(0, 0), tzinfo=dt.timezone.utc),
                title=title, country=country, url=(row.get("url") or "").strip() or None,
                metadata={"checked": row.get("checked", "").strip()},
            )
        # The date is part of the id, so a moved election would otherwise stay
        # listed under its old date as well.
        drop_events_not_in(cur, source="elections", category="elections", keep=keep)
        m = 0
        if os.path.exists(RECENT_CSV_PATH):
            with open(RECENT_CSV_PATH, newline="", encoding="utf-8") as rf:
                for row in csv.DictReader(rf):
                    day = dt.date.fromisoformat(row["date"].strip())
                    country = row["country"].strip().upper()
                    title = row["title"].strip()
                    turnout = (row.get("turnout") or "").strip()
                    upsert_event(
                        cur, source="elections", category="election_results",
                        external_id=f"result-{country}-{day.isoformat()}-{title[:40]}",
                        event_date=dt.datetime.combine(day, dt.time(0, 0), tzinfo=dt.timezone.utc),
                        title=title, description=row["result"].strip(), country=country,
                        url=(row.get("url") or "").strip() or None,
                        metadata={"checked": row.get("checked", "").strip(),
                                  "kind": row.get("kind", "").strip(),
                                  "turnout": float(turnout) if turnout else None},
                    )
                    m += 1
        commit(conn)
    log.info("upserted %d upcoming election dates and %d recent results", len(keep), m)


if __name__ == "__main__":
    run()
