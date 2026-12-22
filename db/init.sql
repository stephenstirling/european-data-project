-- European Data Project — core schema
-- Two tables cover almost everything a security-metrics dashboard needs:
--   metrics -> aggregated numbers over a period (asylum applications this month,
--              cyber incidents this quarter, defense spend this year, ...)
--   events  -> individual dated incidents (a ceasefire violation, a cyber attack,
--              a specific attack reported by name)
-- Every source writes into one or both of these using the same shape, so the
-- API and frontend never need to know which source a row came from.

CREATE TABLE IF NOT EXISTS metrics (
    id            SERIAL PRIMARY KEY,
    source        TEXT NOT NULL,             -- 'gdelt' | 'eurostat' | 'eurepoc' | 'acled' | ...
    category      TEXT NOT NULL,             -- 'conflict' | 'migration' | 'cyber' | 'defense'
    metric_name   TEXT NOT NULL,             -- e.g. 'asylum_applications', 'ceasefire_mentions_volume'
    country       TEXT,                      -- ISO 3166-1 alpha-2, NULL = EU/Europe-wide
    period_start  DATE NOT NULL,
    period_end    DATE NOT NULL,
    value         DOUBLE PRECISION NOT NULL,
    unit          TEXT,                      -- 'count', 'EUR_million', 'percent', ...
    metadata      JSONB,
    fetched_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source, category, metric_name, country, period_start, period_end)
);

CREATE TABLE IF NOT EXISTS events (
    id            SERIAL PRIMARY KEY,
    source        TEXT NOT NULL,
    category      TEXT NOT NULL,
    external_id   TEXT,                      -- source's own id, so re-fetching upserts not duplicates
    event_date    DATE NOT NULL,
    title         TEXT,
    description   TEXT,
    country       TEXT,
    latitude      DOUBLE PRECISION,
    longitude     DOUBLE PRECISION,
    severity      DOUBLE PRECISION,          -- source-specific scale, kept as-is
    url           TEXT,
    metadata      JSONB,
    fetched_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source, external_id)
);

CREATE INDEX IF NOT EXISTS idx_metrics_cat_period ON metrics (category, period_start DESC);
CREATE INDEX IF NOT EXISTS idx_metrics_name        ON metrics (metric_name);
CREATE INDEX IF NOT EXISTS idx_events_cat_date      ON events (category, event_date DESC);
CREATE INDEX IF NOT EXISTS idx_events_country       ON events (country);

-- ---------------------------------------------------------------------------
-- Fetch log: one row per fetcher run, per source.
--
-- This exists so the dashboard can tell the difference between two failures
-- that look identical to a reader:
--   1. the fetcher is broken (API moved, key expired, network down)
--   2. the fetcher is fine, but the source hasn't published anything new
-- Without this table a silently failing fetcher just leaves last month's
-- numbers on screen looking current, which on a data site is worse than
-- showing nothing at all.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fetch_log (
    id            SERIAL PRIMARY KEY,
    source        TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('ok', 'error', 'skipped')),
    rows_written  INTEGER,
    error         TEXT,
    started_at    TIMESTAMPTZ NOT NULL,
    finished_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_fetch_log_source ON fetch_log (source, finished_at DESC);
