# API reference

The live service is at <https://eudataproject.com>. It is read-only: every
route is a `GET`, needs no key, and answers in JSON unless noted. Requests are
rate limited and answers are cached for about five minutes, so please do not
poll faster than that. Dates are `YYYY-MM-DD`. Country codes are ISO 3166-1
alpha-2 where the publisher provides them.

Errors return a JSON object with a `detail` field: `400` for a bad value, `404`
for an unknown panel, `422` for a parameter of the wrong type.

## Panels and charts

| Route | Parameters | Returns |
|---|---|---|
| `/api/panels` | none | Every panel's id, title, source, what it measures and its caveat |
| `/api/chart/{panel}` | `days`, `theme` (`dark` or `light`, default `dark`), `compact` (default `false`) | A Plotly figure for that panel |
| `/api/export/{panel}` | `format` (`csv` or `json`, default `csv`), `days` | The panel's data as a download, with its source, caveat and freshness |

`{panel}` is an id from `/api/panels`. `days` is how far back to look; each
panel has its own default. CSV files start with `#` comment lines, which pandas
skips with `comment="#"`.

## Raw data

| Route | Parameters | Returns |
|---|---|---|
| `/api/metrics` | `category`, `metric_name`, `country`, `since`, `limit` (default 1000, at most 5000) | Values over a period, oldest first |
| `/api/events` | `category`, `country`, `since` (default 30 days ago), `limit` (default 200, at most 500), `upcoming` (default `false`) | Dated events, newest first; with `upcoming=true`, future ones, soonest first |
| `/api/stats` | none | Headline figures and their change from the period before |
| `/api/summary` | none | Events per category in the last 7 days, and the last fetch time |

## Health

| Route | Returns |
|---|---|
| `/api/health` | Whether the service is up |
| `/api/health/sources` | The state of each data fetcher |
| `/api/health/summary` | Overall status and how many sources are stale |

## Example

    curl "https://eudataproject.com/api/events?category=accession&since=2026-01-01"

## Reuse

The figures belong to the publishers named in each answer, so cite them. The
hand-compiled data is [CC BY 4.0](../DATA-LICENSE.md).
