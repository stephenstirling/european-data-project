"""Shared helpers for every fetcher script: one DB connection function and
one upsert function per table. Every fetch_*.py file imports this instead of
talking to psycopg2 directly, so the upsert/dedupe logic lives in one place.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from contextlib import contextmanager

import psycopg2
import psycopg2.extras

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


@contextmanager
def db_conn(retries: int = 5, delay: float = 3.0):
    """Yield a psycopg2 connection, retrying while Postgres is still starting up
    (useful right after `docker compose up` on a NAS, where the db container
    can take a few seconds longer than the fetcher to become ready)."""
    dsn = (
        f"host={os.environ.get('POSTGRES_HOST', 'db')} "
        f"port={os.environ.get('POSTGRES_PORT', '5432')} "
        f"dbname={os.environ['POSTGRES_DB']} "
        f"user={os.environ['POSTGRES_USER']} "
        f"password={os.environ['POSTGRES_PASSWORD']}"
    )
    last_err = None
    for attempt in range(retries):
        try:
            conn = psycopg2.connect(dsn)
            try:
                yield conn
            finally:
                conn.close()
            return
        except psycopg2.OperationalError as err:  # db not ready yet
            last_err = err
            time.sleep(delay)
    raise RuntimeError(f"Could not connect to Postgres after {retries} attempts") from last_err


def upsert_metric(cur, *, source, category, metric_name, country, period_start,
                   period_end, value, unit=None, metadata=None):
    cur.execute(
        """
        INSERT INTO metrics (source, category, metric_name, country, period_start,
                              period_end, value, unit, metadata, fetched_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, now())
        ON CONFLICT (source, category, metric_name, country, period_start, period_end)
        DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit,
                      metadata = EXCLUDED.metadata, fetched_at = now()
        """,
        (source, category, metric_name, country, period_start, period_end,
         value, unit, json.dumps(metadata) if metadata is not None else None),
    )


def upsert_event(cur, *, source, category, external_id, event_date, title=None,
                  description=None, country=None, latitude=None, longitude=None,
                  severity=None, url=None, metadata=None):
    cur.execute(
        """
        INSERT INTO events (source, category, external_id, event_date, title,
                             description, country, latitude, longitude, severity,
                             url, metadata, fetched_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
        ON CONFLICT (source, external_id)
        DO UPDATE SET title = EXCLUDED.title, description = EXCLUDED.description,
                      url = EXCLUDED.url,
                      severity = EXCLUDED.severity, metadata = EXCLUDED.metadata,
                      fetched_at = now()
        """,
        (source, category, external_id, event_date, title, description, country,
         latitude, longitude, severity, url,
         json.dumps(metadata) if metadata is not None else None),
    )


def drop_events_not_in(cur, *, source, category, keep):
    """Remove events that a hand-kept CSV no longer contains.

    An event's id includes its title, so correcting a title inserts a new row
    and would leave the old one on the site. Only for sources whose complete
    list is the CSV; never for a feed.
    """
    if keep:
        cur.execute(
            "DELETE FROM events WHERE source = %s AND category = %s AND NOT (external_id = ANY(%s))",
            (source, category, list(keep)),
        )


def commit(conn):
    conn.commit()


# Request errors quote the address that failed, and some sources take their key
# in the address. Error text is shown publicly at /api/health/sources.
_SECRET_IN_URL = re.compile(r"((?:token|key|api_?key|secret|password|email)=)[^&\s'\")]+", re.I)


def redact(text):
    """Error text with any key or token taken out."""
    return _SECRET_IN_URL.sub(r"\1[removed]", text) if text else text


def record_fetch(source: str, status: str, started_at, rows_written=None, error=None):
    """Write one fetch_log row. Uses its own connection so it still works when
    the caller's transaction has already failed and rolled back — which is
    exactly the case we most need logged.

    Never raises: a logging failure must not turn a recoverable fetch error
    into a crash that stops the remaining sources.
    """
    try:
        with db_conn(retries=2, delay=1.0) as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO fetch_log (source, status, rows_written, error, started_at)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (source, status, rows_written,
                 (redact(str(error))[:2000] if error else None), started_at),
            )
            conn.commit()
    except Exception:
        get_logger("common").exception("could not write fetch_log row for %s", source)


def last_fetch(source: str):
    """(status, finished_at) of the latest run, or None if there is none or it
    cannot be read, in which case the source is simply fetched."""
    try:
        with db_conn(retries=2, delay=1.0) as conn:
            cur = conn.cursor()
            cur.execute("SELECT status, finished_at FROM fetch_log WHERE source = %s "
                        "ORDER BY finished_at DESC LIMIT 1", (source,))
            return cur.fetchone()
    except Exception:
        get_logger("common").exception("could not read fetch_log for %s", source)
        return None


class Skipped(Exception):
    """Raised by a fetcher that is deliberately inactive — no key, no input
    file. Logged as 'skipped' rather than 'error' so a source you haven't set
    up yet doesn't show on the dashboard as a broken one.
    """
