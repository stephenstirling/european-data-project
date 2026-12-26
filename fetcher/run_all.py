"""Runs every fetcher in sequence, recording the outcome of each.

One source failing (a changed API, a timeout, a missing key) never stops the
others — each is wrapped independently, and every run writes a `fetch_log` row
so the dashboard can show when a source last actually succeeded rather than
quietly serving stale numbers as if they were current.

ACLED and EuRepoC are opt-in (see their own files for why) — uncomment their
imports below once you've set up a key / dropped in a CSV.
"""
import datetime as dt

from common import Skipped, get_logger, last_fetch, record_fetch

import fetch_accession
import fetch_agsi         # no-op unless AGSI_API_KEY is set
import fetch_alerts      # no-op unless ALERTS_IN_UA_TOKEN is set
import fetch_eurostat
import fetch_gdelt
import fetch_hrmmu
import fetch_lng
import fetch_nato
import fetch_sipri
import fetch_elections
import fetch_ches
import fetch_entsog
import fetch_unhcr

# import fetch_acled     # needs ACLED_API_KEY + ACLED_EMAIL — see fetch_acled.py
# import fetch_eurepoc   # needs a manually downloaded CSV — see fetch_eurepoc.py

log = get_logger("run_all")

# The key on the left is what the API matches panels against to judge
# freshness — it must stay in sync with `source_key` in PANELS in api/main.py.
FETCHERS = [
    ("gdelt", fetch_gdelt.run),
    ("eurostat", fetch_eurostat.run),
    ("hrmmu", fetch_hrmmu.run),
    ("unhcr", fetch_unhcr.run),
    ("bruegel-lng", fetch_lng.run),
    ("nato", fetch_nato.run),
    ("sipri", fetch_sipri.run),
    ("elections", fetch_elections.run),
    ("ches", fetch_ches.run),
    ("entsog", fetch_entsog.run),
    # Off since 2026-12-26: see WITHDRAWN_SOURCES in api/main.py.
    # ("energy-charts", fetch_power.run),
    ("council-eu", fetch_accession.run),
    ("alerts.in.ua", fetch_alerts.run),
    ("gie-agsi", fetch_agsi.run),
    # ("acled", fetch_acled.run),
    # ("eurepoc", fetch_eurepoc.run),
]


# Hours to leave between requests to a source: (after a success, after a
# failure). The loop runs every 30 minutes, which is far more often than these
# two publish. Anything not listed runs every time. A longer gap here needs a
# matching IDLE_AFTER_HOURS_BY_SOURCE in api/main.py.
MIN_GAP_HOURS = {
    "entsog": (6, 3),           # daily data
    "energy-charts": (0, 3),    # already asks only when a new day is due
}


def too_soon(name, now) -> bool:
    """True when this source was asked recently enough to leave alone."""
    if name not in MIN_GAP_HOURS:
        return False
    last = last_fetch(name)
    if not last:
        return False
    status, finished = last
    after_ok, after_failure = MIN_GAP_HOURS[name]
    gap = after_ok if status == "ok" else after_failure
    return now - finished < dt.timedelta(hours=gap)


def main():
    for name, fn in FETCHERS:
        started = dt.datetime.now(dt.timezone.utc)
        if too_soon(name, started):
            log.info("=== %s was asked recently, leaving it for a later run ===", name)
            continue
        log.info("=== starting %s ===", name)
        try:
            fn()
        except Skipped as reason:
            log.info("=== %s skipped: %s ===", name, reason)
            record_fetch(name, "skipped", started, error=reason)
        except Exception as err:
            log.exception("=== %s failed, continuing with the rest ===", name)
            record_fetch(name, "error", started, error=err)
        else:
            log.info("=== finished %s ===", name)
            record_fetch(name, "ok", started)


if __name__ == "__main__":
    main()
