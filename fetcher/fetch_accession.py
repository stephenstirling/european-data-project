"""EU accession progress.

Three things, with quite different data situations:

1. CHAPTER PROGRESS (seeded, verified) — how many of the 33 negotiating
   chapters each candidate has opened and provisionally closed. There is no
   API; the authoritative record is Council of the EU accession-conference
   press releases. But this barely needs automating: an Accession Conference
   happens a handful of times a year, so `data/accession_chapters.csv` is
   hand-maintained. Its as_of column is the day it was last checked.

2. MILESTONES (seeded, verified) — dated events, same source, loaded into the
   `events` table so the accession tab gets a timeline.

3. ACQUIS ALIGNMENT SCORES (optional, needs download) — Bruegel publishes a
   structured panel dataset converting the Commission's annual qualitative
   enlargement assessments into numerical scores for eight candidate
   countries, 2020-2025:
   https://www.bruegel.org/dataset/eu-candidate-countries-acquis-alignment-dataset-2020-2025
   Download their file to data/bruegel_alignment.csv and set COLUMN_MAP below
   after checking the actual headers. NOT seeded with invented numbers — a
   fabricated score is worse than an empty chart.

WHY CHAPTER COUNTS RATHER THAN A CLUSTER MATRIX: a cluster-by-cluster grid
would be the prettier visual, but Serbia's per-cluster status could not be
verified to the same standard as its chapter totals, and a tracker with wrong
cells is worse than a plainer one with right numbers. Chapter counts are
stated directly in Council records for every candidate.
"""
from __future__ import annotations

import csv
import datetime as dt
import os

from common import Skipped, commit, db_conn, drop_events_not_in, get_logger, upsert_event, upsert_metric

log = get_logger("fetch_accession")

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
CHAPTERS_CSV = os.environ.get("ACCESSION_CHAPTERS_CSV",
                               os.path.join(DATA_DIR, "accession_chapters.csv"))
MILESTONES_CSV = os.environ.get("ACCESSION_MILESTONES_CSV",
                                 os.path.join(DATA_DIR, "accession_milestones.csv"))
CANADA_CSV = os.environ.get("CANADA_EU_CSV", os.path.join(DATA_DIR, "canada_eu_milestones.csv"))
BRUEGEL_CSV = os.environ.get("BRUEGEL_CSV", os.path.join(DATA_DIR, "bruegel_alignment.csv"))

TOTAL_CHAPTERS = 33

# Fill in after downloading Bruegel's file and checking its real headers.
BRUEGEL_COLUMN_MAP = {"country": "country", "year": "year", "score": "score"}

# Numeric encoding for the stage field, so it can live in the metrics table
# alongside everything else. Higher means further along.
STAGE_CODES = {
    "potential_candidate": 0,
    "candidate_no_framework": 1,
    "frozen": 1,
    "negotiating": 2,
}


def _rows(path):
    """Read a CSV, skipping the `#` comment lines used for provenance notes."""
    with open(path, newline="", encoding="utf-8") as f:
        lines = [ln for ln in f if not ln.lstrip().startswith("#")]
    return list(csv.DictReader(lines))


def load_chapters(cur) -> int:
    if not os.path.exists(CHAPTERS_CSV):
        raise Skipped(f"no chapters CSV at {CHAPTERS_CSV}")

    count = 0
    for row in _rows(CHAPTERS_CSV):
        code = (row.get("country_code") or "").strip()
        if not code:
            continue
        try:
            as_of = dt.date.fromisoformat(row["as_of"].strip())
        except (KeyError, ValueError):
            log.warning("skipping %s: unparseable as_of", code)
            continue

        opened = int(row["chapters_opened"] or 0)
        closed = int(row["chapters_closed"] or 0)
        # Three MUTUALLY EXCLUSIVE bands that sum to 33, so they can be
        # stacked without double-counting. `closed` is a subset of `opened` in
        # the source records, so stacking those two directly would overcount
        # every closed chapter twice.
        series = {
            "chapters_closed": closed,
            "chapters_in_progress": opened - closed,
            "chapters_remaining": TOTAL_CHAPTERS - opened,
            # Kept as reported, for reference and for the ticker.
            "chapters_opened_total": opened,
            "accession_stage": STAGE_CODES.get((row.get("stage") or "").strip(), 0),
        }
        clusters = (row.get("clusters_opened") or "").strip()
        if clusters:
            series["clusters_opened"] = int(clusters)

        for metric, value in series.items():
            upsert_metric(
                cur, source="council-eu", category="accession", metric_name=metric,
                country=code, period_start=as_of, period_end=as_of,
                value=float(value), unit="chapters" if "chapter" in metric else "count",
                metadata={"country_name": row.get("country"), "stage": row.get("stage"),
                           "total_chapters": TOTAL_CHAPTERS},
            )
            count += 1
    log.info("upserted %d accession chapter metrics", count)
    return count


def load_milestones(cur) -> int:
    if not os.path.exists(MILESTONES_CSV):
        log.info("no milestones CSV, skipping that part")
        return 0
    keep = []
    for row in _rows(MILESTONES_CSV):
        try:
            when = dt.date.fromisoformat(row["date"].strip())
        except (KeyError, ValueError):
            continue
        title = (row.get("title") or "").strip()
        if not title:
            continue
        keep.append(f"{row['date'].strip()}:{row.get('country_code','')}:{title[:60]}")
        upsert_event(
            cur, source="council-eu", category="accession",
            # Date + country + title is stable, so re-running upserts rather
            # than duplicating.
            external_id=keep[-1],
            event_date=when, title=title,
            country=(row.get("country_code") or "").strip() or None,
            url=(row.get("url") or "").strip() or None,
        )
    drop_events_not_in(cur, source="council-eu", category="accession", keep=keep)
    log.info("upserted %d accession milestones", len(keep))
    return len(keep)


def load_canada(cur) -> int:
    """Canada-EU relationship milestones. Their own event category so the
    accession feed stays about candidate countries."""
    if not os.path.exists(CANADA_CSV):
        return 0
    keep = []
    for row in _rows(CANADA_CSV):
        try:
            when = dt.date.fromisoformat(row["date"].strip())
        except (KeyError, ValueError):
            continue
        title = (row.get("title") or "").strip()
        if not title:
            continue
        keep.append(f"{row['date'].strip()}:{title[:60]}")
        upsert_event(
            cur, source="canada-eu", category="canada_eu",
            external_id=keep[-1],
            event_date=when, title=title, country="CA",
            url=(row.get("url") or "").strip() or None,
        )
    drop_events_not_in(cur, source="canada-eu", category="canada_eu", keep=keep)
    log.info("upserted %d Canada-EU milestones", len(keep))
    return len(keep)


def load_bruegel(cur) -> int:
    if not os.path.exists(BRUEGEL_CSV):
        log.info("no Bruegel CSV at %s — alignment scores will be empty. Download "
                  "from bruegel.org and check BRUEGEL_COLUMN_MAP.", BRUEGEL_CSV)
        return 0
    count = 0
    for row in _rows(BRUEGEL_CSV):
        try:
            year = int(str(row[BRUEGEL_COLUMN_MAP["year"]]).strip()[:4])
            score = float(row[BRUEGEL_COLUMN_MAP["score"]])
            country = str(row[BRUEGEL_COLUMN_MAP["country"]]).strip()
        except (KeyError, ValueError, TypeError):
            continue
        upsert_metric(
            cur, source="bruegel", category="accession",
            metric_name="acquis_alignment_score", country=country,
            period_start=dt.date(year, 1, 1), period_end=dt.date(year, 12, 31),
            value=score, unit="score_0_100",
            metadata={"note": "Bruegel coding of European Commission qualitative assessments"},
        )
        count += 1
    log.info("upserted %d Bruegel alignment scores", count)
    return count


def run():
    with db_conn() as conn:
        cur = conn.cursor()
        load_chapters(cur)
        commit(conn)
        load_milestones(cur)
        commit(conn)
        load_canada(cur)
        commit(conn)
        load_bruegel(cur)
        commit(conn)


if __name__ == "__main__":
    run()
