"""Party positions on the EU — Chapel Hill Expert Survey (CHES) 2024 wave.

Hundreds of country experts rate each national party's general position on
European integration. This turns those ratings into a share of each country's
vote: how much of the vote at the last national election went to parties
rated in favour of, mixed on, or opposed to the EU.

There is no official "pro-EU" label for parties, so the classification is
the survey's, applied by a stated rule on its 7-point scale:
    eu_position >= 5      "in favour"   (somewhat in favour to strongly in favour)
    3 < eu_position < 5   "mixed"       (somewhat opposed to somewhat in favour)
    eu_position <= 3      "opposed"     (strongly opposed to somewhat opposed)
Remaining vote (parties not rated, independents, below threshold, other)
is reported as "other / not rated" so the bands always add to 100.

TIMING, AND WHY IT IS NOT "LATEST": the survey ran Oct-Dec 2024 and its vote
shares are the last national election BEFORE it. Elections since then (for
example Germany in 2025) are not reflected, and each stored point carries the
election year as its period so the panel can show it.

CSV: https://github.com/chesdata/chesdata.github.io/releases/download/ches-europe/CHES_2024_final_v2.csv
Columns used: country (numeric CHES code), party, electionyear, vote, eu_position.
Cite: Rovny, Polk, Bakker, Hooghe, Jolly, Marks, Steenbergen & Vachudova (2025),
"The 2024 Chapel Hill Expert Survey on political party positioning in Europe",
Electoral Studies 97. Vote shares to Dec 2023 come from ParlGov (Doring & Manow).

Metrics (category 'elections', country = ISO alpha-2, period = Jan 1 of the
election year, value in percent of the vote):
  ches_pro_eu_vote_pct, ches_mixed_eu_vote_pct, ches_opposed_eu_vote_pct,
  ches_other_vote_pct
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import os
from collections import defaultdict

import requests

from common import Skipped, commit, db_conn, get_logger, upsert_metric

log = get_logger("fetch_ches")

URL = os.environ.get(
    "CHES_CSV_URL",
    "https://github.com/chesdata/chesdata.github.io/releases/download/"
    "ches-europe/CHES_2024_final_v2.csv")

# Numeric country codes from the CHES 2024 codebook.
COUNTRY = {
    1: "BE", 2: "DK", 3: "DE", 4: "GR", 5: "ES", 6: "FR", 7: "IE", 8: "IT",
    10: "NL", 11: "GB", 12: "PT", 13: "AT", 14: "FI", 16: "SE", 20: "BG",
    21: "CZ", 22: "EE", 23: "HU", 24: "LV", 25: "LT", 26: "PL", 27: "RO",
    28: "SK", 29: "SI", 31: "HR", 34: "TR", 35: "NO", 36: "CH", 37: "MT",
    38: "LU", 40: "CY", 45: "IS",
}
PRO_MIN, OPPOSED_MAX = 5.0, 3.0


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def run():
    resp = requests.get(URL, timeout=60, headers={"User-Agent": "european-data-project/1.0"})
    resp.raise_for_status()
    reader = csv.DictReader(io.StringIO(resp.text.lstrip("﻿")))
    need = {"country", "party", "electionyear", "vote", "eu_position"}
    if not need <= set(reader.fieldnames or []):
        raise RuntimeError(f"unexpected CHES columns: {reader.fieldnames}")

    agg = defaultdict(lambda: {"pro": 0.0, "mixed": 0.0, "opposed": 0.0, "year": None})
    for row in reader:
        code = COUNTRY.get(int(float(row["country"])))
        vote, pos, year = _f(row["vote"]), _f(row["eu_position"]), _f(row["electionyear"])
        if not code or vote is None or pos is None or year is None:
            continue
        a = agg[code]
        a["year"] = int(year)
        band = "pro" if pos >= PRO_MIN else "opposed" if pos <= OPPOSED_MAX else "mixed"
        a[band] += vote

    if not agg:
        raise Skipped("CHES file had no usable rows")

    written = 0
    with db_conn() as conn:
        cur = conn.cursor()
        for code, a in agg.items():
            rated = a["pro"] + a["mixed"] + a["opposed"]
            scale = 100.0 / rated if rated > 100.0 else 1.0   # a few countries sum to ~103
            parts = {"pro": a["pro"] * scale, "mixed": a["mixed"] * scale,
                     "opposed": a["opposed"] * scale}
            parts["other"] = max(0.0, 100.0 - sum(parts.values()))
            start = dt.date(a["year"], 1, 1)
            for band, value in parts.items():
                upsert_metric(
                    cur, source="ches", category="elections",
                    metric_name=("ches_other_vote_pct" if band == "other"
                                 else f"ches_{band}_eu_vote_pct"),
                    country=code, period_start=start, period_end=dt.date(a["year"], 12, 31),
                    value=round(value, 2), unit="percent_of_vote",
                    metadata={"election_year": a["year"], "survey": "CHES 2024"},
                )
                written += 1
        commit(conn)
    log.info("upserted %d CHES EU-stance vote-share points for %d countries", written, len(agg))


if __name__ == "__main__":
    run()
