"""GDELT 2.0 DOC API fetcher.

No API key needed. Free, updated continuously, covers 100+ languages.
Docs: https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/

We use two modes per topic:
  - ArtList     -> individual recent articles, stored as `events`
  - TimelineVolInfo -> daily share of global news volume mentioning the topic,
                        stored as `metrics`. This is a *media attention* signal,
                        not a verified event count — treat it as "how much the
                        news is talking about X", useful for trend lines, not
                        as a substitute for a primary source like ACLED.

IMPORTANT: the DOC API is rate limited to roughly 1 request per 5 seconds.
This script sleeps between calls and backs off on HTTP 429.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time

import requests

from common import commit, db_conn, get_logger, upsert_event, upsert_metric

log = get_logger("fetch_gdelt")

BASE_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
SLEEP_BETWEEN_CALLS = 7  # seconds — GDELT asks for at most one call per 5 s
RETRY_WAITS = (20, 45)  # back-off after a network error or 5xx only

# GDELT throttles by IP, and a 429 means the IP is in a penalty window that
# every further request extends. Retrying inside the run made it worse: on
# 8 Oct the NAS was refused on the FIRST call of every run for days. So a 429
# now ends the run at once and GDELT is skipped for a cooldown that doubles
# on each refusal (1 h, 2 h, 4 h ... capped at 24 h) and resets on success.
STATE_PATH = os.environ.get(
    "GDELT_STATE_PATH",
    os.path.join(os.path.dirname(__file__), "data", "gdelt_state.json"))
MIN_INTERVAL = dt.timedelta(minutes=55)  # data is daily; hourly is plenty
COOLDOWN_BASE = dt.timedelta(hours=1)
COOLDOWN_MAX = dt.timedelta(hours=24)
HEADERS = {"User-Agent": "european-data-project/1.0 (+https://eudataproject.com)"}

# Look-back windows are wider than the fetch interval on purpose. Articles
# upsert on URL and timeline points on date, so overlap costs nothing — and a
# run lost to rate limiting is back-filled by the next one that succeeds,
# instead of leaving a permanent hole. (The original 1-day article window meant
# one bad day of 429s was a day of stories gone for good.)
ARTICLE_TIMESPAN = "3d"
TIMELINE_TIMESPAN = "2weeks"

QUERIES = {
    "conflict": '("ceasefire violation" OR "ceasefire breach" OR "truce violation") sourcelang:eng',
    "migration": '("irregular border crossing" OR "migrant crossing") (Europe OR EU) sourcelang:eng',
    "cyber": '("cyberattack" OR "ransomware attack") (Europe OR EU) sourcelang:eng',
    "defense": '("defence spending" OR "defense spending" OR "military budget") (NATO OR EU OR Europe) sourcelang:eng',
    "ukraine": '(Ukraine OR Ukrainian) ("strike" OR "shelling" OR "drone attack" OR "missile attack") sourcelang:eng',
}


class GdeltError(RuntimeError):
    pass


class RateLimited(GdeltError):
    pass


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _load_state() -> dict:
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    try:
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(tmp, STATE_PATH)
    except OSError as err:
        log.warning("could not save GDELT state: %s", err)


def _ts(value):
    try:
        return dt.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _get(params: dict) -> dict:
    """One DOC API call, retried on rate limiting and transient failures.

    GDELT signals overload two ways: HTTP 429, and sometimes HTTP 200 with a
    plain-text notice instead of JSON. Both are treated as "wait and retry".
    """
    params = {**params, "format": "json"}
    last_err = None
    for attempt, wait in enumerate((0,) + RETRY_WAITS):
        if wait:
            log.warning("GDELT retry %d/%d in %ds (%s)", attempt, len(RETRY_WAITS),
                        wait, last_err)
            time.sleep(wait)
        try:
            resp = requests.get(BASE_URL, params=params, timeout=45, headers=HEADERS)
        except requests.RequestException as err:
            last_err = f"network: {err.__class__.__name__}"
            continue
        if resp.status_code == 429:
            raise RateLimited("HTTP 429")
        if resp.status_code >= 500:
            last_err = f"HTTP {resp.status_code}"
            continue
        resp.raise_for_status()
        try:
            return resp.json()
        except ValueError:
            # Empty body is GDELT's way of saying "no matches".
            text = resp.text.strip()
            if not text:
                return {}
            if "limit requests" in text.lower():
                raise RateLimited("rate-limit notice")
            last_err = f"non-JSON reply: {text[:80]!r}"
            continue
    raise GdeltError(f"gave up after {len(RETRY_WAITS) + 1} attempts: {last_err}")


def fetch_recent_articles(cur, category: str, query: str, max_records: int = 50) -> int:
    data = _get({
        "query": query,
        "mode": "artlist",
        "maxrecords": max_records,
        "timespan": ARTICLE_TIMESPAN,
        "sort": "datedesc",
    })
    articles = data.get("articles", [])
    for art in articles:
        seen = art.get("seendate")  # e.g. '20260917T120000Z'
        try:
            event_date = dt.datetime.strptime(seen[:8], "%Y%m%d").date()
        except (TypeError, ValueError):
            event_date = dt.date.today()
        upsert_event(
            cur,
            source="gdelt",
            category=category,
            external_id=art.get("url"),
            event_date=event_date,
            title=art.get("title"),
            description=None,
            country=None,  # sourcecountry is the outlet's country, not the event's — see README
            url=art.get("url"),
            metadata={"domain": art.get("domain"), "sourcecountry": art.get("sourcecountry"),
                      "language": art.get("language")},
        )
    log.info("category=%s: upserted %d article events", category, len(articles))
    return len(articles)


def fetch_volume_timeline(cur, category: str, query: str) -> int:
    data = _get({
        "query": query,
        "mode": "timelinevol",
        "timespan": TIMELINE_TIMESPAN,
    })
    rows = 0
    for series in data.get("timeline", []):
        for point in series.get("data", []):
            date_str = point.get("date")  # '2026-09-17T00:00:00Z'
            try:
                d = dt.datetime.fromisoformat(date_str.replace("Z", "+00:00")).date()
            except (TypeError, ValueError):
                continue
            upsert_metric(
                cur,
                source="gdelt",
                category=category,
                metric_name="news_volume_share",
                country=None,
                period_start=d,
                period_end=d,
                value=float(point.get("value", 0)),
                unit="percent_of_monitored_news",
                metadata={"series": series.get("series")},
            )
            rows += 1
    log.info("category=%s: upserted %d volume-timeline points", category, rows)
    return rows


def run():
    """Fetch every topic, then fail loudly if anything was missed.

    Each call is independent, so one failure never blocks the rest. But the
    run is reported as failed if ANY call gave up, so the dashboard never says
    "last successful fetch: today" over a chart that has stopped moving.
    """
    state = _load_state()
    now = _now()
    until = _ts(state.get("cooldown_until"))
    if until and now < until:
        # An error, not Skipped: the dashboard shows "skipped" as "not
        # configured", and this source is configured but being refused.
        raise GdeltError(f"GDELT cooling down after a 429 until {until:%H:%M} UTC")
    last_ok = _ts(state.get("last_ok"))
    if last_ok and now - last_ok < MIN_INTERVAL:
        log.info("GDELT fetched %s ago; next fetch after the hour",
                 str(now - last_ok).split(".")[0])
        return

    failures = []
    calls = 0
    limited = False
    with db_conn() as conn:
        cur = conn.cursor()
        for category, query in QUERIES.items():
            for label, fn in (("articles", fetch_recent_articles),
                               ("timeline", fetch_volume_timeline)):
                if calls:
                    time.sleep(SLEEP_BETWEEN_CALLS)
                calls += 1
                try:
                    fn(cur, category, query)
                    commit(conn)
                except RateLimited:
                    conn.rollback()
                    limited = True
                    failures.append(f"{category}/{label}")
                    break
                except Exception as err:
                    conn.rollback()
                    log.error("%s fetch failed for category=%s: %s", label, category, err)
                    failures.append(f"{category}/{label}")
            if limited:
                break

    if limited:
        strikes = int(state.get("strikes", 0)) + 1
        wait = min(COOLDOWN_BASE * (2 ** (strikes - 1)), COOLDOWN_MAX)
        state.update(strikes=strikes, cooldown_until=(now + wait).isoformat())
        _save_state(state)
        raise GdeltError(f"GDELT rate limited after {calls} call(s); pausing GDELT "
                         f"for {wait} (refusal #{strikes} in a row)")

    state.update(strikes=0, cooldown_until=None)
    if not failures:
        state["last_ok"] = now.isoformat()
    _save_state(state)
    if failures:
        raise GdeltError(f"{len(failures)} of {calls} GDELT calls failed: "
                         + ", ".join(failures))


if __name__ == "__main__":
    run()
