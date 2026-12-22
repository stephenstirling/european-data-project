"""Ukraine air raid alerts — alerts.in.ua.

This is the only source in the whole project that is genuinely real-time
rather than "recent". Alerts start and end within minutes, so each fetch is
a snapshot: how many oblasts are under an active air raid alert right now.
Run often enough (the default 30-minute cycle is coarse for this) and the
series becomes a usable picture of daily alert pressure.

Needs a free token: request one at https://devs.alerts.in.ua or by emailing
api@alerts.in.ua. Set ALERTS_IN_UA_TOKEN to enable; without it this is a
no-op and the rest of the project runs normally.

The IoT endpoint used here returns a flat array of oblast statuses, which is
the cheapest call they offer and enough for a count. There is also an official
state API at api.ukrainealarm.com (separate key, apply via their form) if you
would rather use the government source.

RATE LIMITS: the client libraries default to a minimum 5 seconds between
identical requests. One call per fetch cycle is well inside that.
"""
from __future__ import annotations

import datetime as dt
import os

import requests

from common import Skipped, commit, db_conn, get_logger, upsert_metric

log = get_logger("fetch_alerts")

ENDPOINT = "https://api.alerts.in.ua/v1/iot/active_air_raid_alerts_by_oblast.json"

# The endpoint returns one status character per oblast, in a fixed order.
# "A" = full oblast alert, "P" = partial (some communities), "N" = no alert.
ACTIVE_CODES = {"A", "P"}


def run():
    token = os.environ.get("ALERTS_IN_UA_TOKEN")
    if not token:
        log.info("ALERTS_IN_UA_TOKEN not set — skipping air raid alerts (optional source).")
        raise Skipped("ALERTS_IN_UA_TOKEN not set")

    resp = requests.get(ENDPOINT, params={"token": token}, timeout=30,
                         headers={"User-Agent": "european-data-project/1.0"})
    resp.raise_for_status()
    payload = resp.json()

    # The IoT endpoint returns either a status string or a list, depending on
    # the variant. Handle both rather than assuming.
    if isinstance(payload, str):
        statuses = list(payload)
    elif isinstance(payload, list):
        statuses = [str(x)[:1] for x in payload]
    else:
        log.warning("Unexpected payload shape from alerts.in.ua: %s", type(payload))
        return

    active = sum(1 for s in statuses if s.upper() in ACTIVE_CODES)
    today = dt.date.today()

    with db_conn() as conn:
        cur = conn.cursor()
        # A snapshot, not a daily total: this overwrites within the day, so the
        # stored value is "oblasts under alert as of the last fetch".
        upsert_metric(
            cur,
            source="alerts.in.ua",
            category="ukraine",
            metric_name="oblasts_under_alert",
            country="UA",
            period_start=today,
            period_end=today,
            value=float(active),
            unit="oblasts",
            metadata={"total_oblasts": len(statuses),
                       "snapshot_utc": dt.datetime.now(dt.timezone.utc).isoformat()},
        )
        commit(conn)
    log.info("air raid snapshot: %d/%d oblasts under alert", active, len(statuses))


if __name__ == "__main__":
    run()
