"""Eurostat Statistics API fetcher.

No key needed. Docs: https://wikis.ec.europa.eu/x/KgWyBQ
Request shape:
  https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/{dataset}?format=JSON&lang=EN&{filters}

Eurostat replies in JSON-stat (a compact cube format: dimensions + a flat
value array/dict), not a plain table, so this file includes a small generic
JSON-stat decoder before the actual dataset configs.

DATASET CODES: Eurostat renames/retires dataset codes occasionally, and the
filter dimensions a dataset accepts change with it. The codes below were
correct at the time of writing.
Before relying on this in production, confirm the code still resolves by
opening https://ec.europa.eu/eurostat/databrowser and searching for the
series you want — the "online data code" shown there is what goes in
DATASETS below. If a code 404s, that's almost certainly what changed.
"""
from __future__ import annotations

import calendar
import datetime as dt

import requests

from common import commit, db_conn, get_logger, upsert_metric

log = get_logger("fetch_eurostat")

BASE_URL = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"

# Each entry: dataset code, our category/metric_name, unit, and any filters
# to pin the dataset down to the single slice we want (so only geo & time
# vary in the response). Add more entries here to track more series.
DATASETS = [
    {
        "code": "migr_asyappctzm",  # asylum applicants, monthly, by citizenship
        "category": "migration",
        "metric_name": "asylum_applications",
        "unit": "count",
        # The dimension is "applicant" (TOTAL / FRST first-time / SSEQ subsequent),
        # not "asyl_app" — the old name made Eurostat answer HTTP 400 and the
        # panel sat empty. Verified against the live dataset structure.
        "filters": {"citizen": "TOTAL", "applicant": "TOTAL", "sex": "T", "age": "TOTAL"},
    },
    {
        "code": "migr_eirfs",  # third-country nationals refused entry at the external border
        "category": "migration",
        "metric_name": "border_entry_refusals",
        "unit": "count",
        # border (LAND/SEA/AIR) and reason (11 grounds for refusal) must be
        # pinned to TOTAL too. Left open they produced 44 values per country
        # and year that overwrote one another, so the panel showed whichever
        # breakdown happened to be written last instead of the total.
        "filters": {"citizen": "TOTAL", "border": "TOTAL", "reason": "TOTAL"},
    },

    # --- Ukraine war series -------------------------------------------------
    # Temporary protection is the EU's Ukraine-specific legal instrument
    # (Council decision of 4 March 2022), so these are the closest thing to an
    # official, automated measure of the war's displacement footprint in Europe.
    #
    # These two were originally labelled the wrong way round. Eurostat's own
    # titles, checked against the live API:
    #   migr_asytpsm   "Beneficiaries of temporary protection at the end of the
    #                   month" -> a STOCK of people (EU27 ~4.36 million, Jul 2026)
    #   migr_asytpspop "Beneficiaries of temporary protection - per thousand
    #                   persons" -> a RATE per 1,000 residents (Germany ~15)
    # The rate dataset also has no sex or age dimension, which is why the old
    # filter returned HTTP 400.
    {
        "code": "migr_asytpsm",
        "category": "ukraine",
        "metric_name": "temporary_protection_beneficiaries",
        "unit": "count",
        "filters": {"citizen": "UA", "sex": "T", "age": "TOTAL"},
    },
    {
        "code": "migr_asytpspop",
        "category": "ukraine",
        "metric_name": "temporary_protection_per_1000",
        "unit": "per_1000_residents",
        "filters": {"citizen": "UA"},
    },

    # --- Defense spending ---------------------------------------------------
    # COFOG classification: GF02 is "Defence". This replaces the news-volume
    # proxy the defense panel used to rely on with actual budget figures.
    {
        "code": "gov_10a_exp",
        "category": "defense",
        "metric_name": "defence_expenditure_pct_gdp",
        "unit": "percent_of_gdp",
        "filters": {"cofog99": "GF02", "na_item": "TE", "sector": "S13", "unit": "PC_GDP"},
    },
]


def _parse_time_code(code: str) -> tuple[dt.date, dt.date]:
    """Eurostat time codes. The dissemination API currently sends monthly
    periods as 'YYYY-MM' and quarters as 'YYYY-Qn'; older output used
    'YYYYMmm' / 'YYYYQn'. Both are accepted.

    An unrecognised code raises rather than falling back to "annual". The
    original fallback silently turned '2026-07' into the whole of 2026, so
    every month of a year collapsed onto 1 January and overwrote the last —
    a monthly series quietly became one point per year.
    """
    import re
    code = code.strip()
    m = re.fullmatch(r"(\d{4})-?M?(\d{2})", code)          # 2026-07, 2026M07
    if m and "Q" not in code:
        year, month = int(m.group(1)), int(m.group(2))
        if 1 <= month <= 12 and (len(code) == 7 or "M" in code):
            last_day = calendar.monthrange(year, month)[1]
            return dt.date(year, month, 1), dt.date(year, month, last_day)
    m = re.fullmatch(r"(\d{4})-?Q([1-4])", code)            # 2026-Q2, 2026Q2
    if m:
        year, q = int(m.group(1)), int(m.group(2))
        start_month = (q - 1) * 3 + 1
        end_month = start_month + 2
        last_day = calendar.monthrange(year, end_month)[1]
        return dt.date(year, start_month, 1), dt.date(year, end_month, last_day)
    if re.fullmatch(r"\d{4}", code):                        # 2025
        year = int(code)
        return dt.date(year, 1, 1), dt.date(year, 12, 31)
    raise ValueError(f"unrecognised Eurostat time code: {code!r}")


def _decode_jsonstat(js: dict) -> list[dict]:
    """Turn a JSON-stat cube into a flat list of {dim_id: category_code, ..., 'value': v}."""
    dim_ids = js["id"]
    sizes = js["size"]
    dims = js["dimension"]

    # position -> code, per dimension (index category gives code -> position)
    pos_to_code = []
    for dim_id in dim_ids:
        index = dims[dim_id]["category"]["index"]
        # index maps code -> position OR, for size-1 dims, may be a plain list
        if isinstance(index, dict):
            ordered = sorted(index.items(), key=lambda kv: kv[1])
            pos_to_code.append([code for code, _ in ordered])
        else:
            pos_to_code.append(list(index))

    raw_values = js["value"]
    if isinstance(raw_values, dict):
        items = ((int(k), v) for k, v in raw_values.items())
    else:
        items = enumerate(raw_values)

    # row-major flattening: last dimension varies fastest
    strides = [1] * len(sizes)
    for i in range(len(sizes) - 2, -1, -1):
        strides[i] = strides[i + 1] * sizes[i + 1]

    rows = []
    for flat_index, value in items:
        if value is None:
            continue
        remainder = flat_index
        combo = {}
        for dim_id, stride, size, codes in zip(dim_ids, strides, sizes, pos_to_code):
            pos = remainder // stride
            remainder %= stride
            if pos < len(codes):
                combo[dim_id] = codes[pos]
        combo["value"] = value
        rows.append(combo)
    return rows


def fetch_dataset(cur, cfg: dict) -> int:
    params = {"format": "JSON", "lang": "EN", **cfg["filters"]}
    resp = requests.get(f"{BASE_URL}/{cfg['code']}", params=params, timeout=60,
                         headers={"User-Agent": "european-data-project/1.0"})
    resp.raise_for_status()
    js = resp.json()
    # Every dimension except geo and time must be pinned to a single value.
    # Otherwise several values share one (country, period) key and the upsert
    # keeps only the last — silently wrong numbers rather than an error.
    unpinned = [f"{d}({n})" for d, n in zip(js.get("id", []), js.get("size", []))
                if d not in ("geo", "time") and n > 1]
    if unpinned:
        raise ValueError(f"{cfg['code']}: dimensions not pinned by filters: "
                         f"{', '.join(unpinned)} — add them to DATASETS")
    rows = _decode_jsonstat(js)

    count = 0
    for row in rows:
        geo = row.get("geo")
        time_code = row.get("time")
        if not geo or not time_code:
            continue
        period_start, period_end = _parse_time_code(time_code)
        upsert_metric(
            cur,
            source="eurostat",
            category=cfg["category"],
            metric_name=cfg["metric_name"],
            country=geo,
            period_start=period_start,
            period_end=period_end,
            value=float(row["value"]),
            unit=cfg["unit"],
            metadata={"dataset": cfg["code"]},
        )
        count += 1
    log.info("dataset=%s: upserted %d rows", cfg["code"], count)
    return count


def run():
    with db_conn() as conn:
        cur = conn.cursor()
        for cfg in DATASETS:
            try:
                fetch_dataset(cur, cfg)
                commit(conn)
            except Exception:
                log.exception("fetch failed for dataset=%s", cfg["code"])




# ---------------------------------------------------------------------------
# Filter validation
#
# The filter dimension names in DATASETS were inferred from Eurostat's
# documentation rather than observed from the live API, and Eurostat renames
# dimensions between dataset revisions. A wrong name fails in the worst
# possible way: the API ignores it, returns the unfiltered series or nothing
# at all, and the fetch logs "upserted 0 rows" as a success.
#
# This validates each configured filter against the dataset's actual
# structure, without writing anything:
#
#     docker compose run --rm fetcher python fetch_eurostat.py --check
# ---------------------------------------------------------------------------
def _structure(code: str) -> dict:
    """Fetch one period of a dataset purely to read its dimension structure.

    No configured filters are sent — that is the point. If a filter name is
    wrong, including it is exactly what hides the problem.
    """
    resp = requests.get(
        f"{BASE_URL}/{code}",
        params={"format": "JSON", "lang": "EN", "lastTimePeriod": 1},
        timeout=90,
        headers={"User-Agent": "european-data-project/1.0"},
    )
    resp.raise_for_status()
    return resp.json()


def _dimensions(js: dict) -> dict:
    """{dimension_id: {code: label}} from a JSON-stat payload."""
    out = {}
    dim = js.get("dimension") or {}
    for dim_id in (js.get("id") or list(dim.keys())):
        entry = dim.get(dim_id) or {}
        cat = entry.get("category") or {}
        index = cat.get("index") or {}
        labels = cat.get("label") or {}
        codes = list(index.keys()) if isinstance(index, dict) else list(index)
        out[dim_id] = {c: labels.get(c, "") for c in codes}
    return out


def check() -> int:
    problems = 0
    for cfg in DATASETS:
        code = cfg["code"]
        print(f"\n{code}  ({cfg['category']}/{cfg['metric_name']})")
        try:
            js = _structure(code)
        except Exception as err:
            print(f"  FAIL  could not fetch structure: {err}")
            print("        a 404 here means the dataset code itself has changed or retired")
            problems += 1
            continue

        dims = _dimensions(js)
        print(f"  dimensions: {', '.join(dims) or '(none reported)'}")
        loose = [d for d, codes in dims.items()
                 if d not in ("geo", "time") and len(codes) > 1 and d not in cfg["filters"]]
        for d in loose:
            print(f"  FAIL  dimension '{d}' has {len(dims[d])} values but no filter — "
                  f"values would overwrite each other")
            problems += 1

        for key, want in cfg["filters"].items():
            if key not in dims:
                near = [d for d in dims if d.lower().startswith(key.lower()[:3])]
                print(f"  FAIL  filter '{key}' is not a dimension of this dataset")
                if near:
                    print(f"        did you mean: {', '.join(near)}")
                else:
                    print(f"        available: {', '.join(dims)}")
                problems += 1
                continue

            valid = dims[key]
            if want not in valid:
                sample = list(valid)[:8]
                print(f"  FAIL  '{key}={want}' is not a valid code")
                print(f"        valid codes include: {', '.join(sample)}"
                       + (" ..." if len(valid) > len(sample) else ""))
                problems += 1
            else:
                label = valid[want]
                print(f"  ok    {key}={want}" + (f"  ({label})" if label else ""))

    print()
    if problems:
        print(f"{problems} problem(s). Fix the filters in DATASETS before relying on this data.")
        print("Panels fed by a broken filter will look empty rather than wrong,")
        print("which is why this is worth running before you trust the dashboard.")
    else:
        print("All filters validate against the live dataset structures.")
    return 1 if problems else 0


if __name__ == "__main__":
    import sys
    if "--check" in sys.argv:
        raise SystemExit(check())
    run()
