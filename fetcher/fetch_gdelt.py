"""GDELT news coverage, from the 15-minute GKG bulk files.

WHY NOT THE DOC API ANY MORE
The DOC API (api.gdeltproject.org) began refusing every request from this
server's IP with HTTP 429 in early October 2026, including single requests
after many idle hours, so it could not be waited out. The old client is kept
in fetch_gdelt_docapi.py for reference.

GDELT also publishes everything it monitors as plain files every 15 minutes
on data.gdeltproject.org, which is not rate limited. The Global Knowledge
Graph (GKG) file lists every English-language article seen in that window with
its URL, page title, themes and locations. This module downloads the newest
file(s), applies a headline rule per topic and records:

  events  - matching articles (title, URL, outlet) for the "Latest reports"
            feeds, de-duplicated on URL
  metrics - per topic per day, the share of all English articles GDELT saw
            that day whose HEADLINE matches: `headline_share`, in percent

This is a media-attention signal, exactly as before, but it is NOT the same
number the DOC API gave (that matched full article text). Headlines are
stricter, so levels are lower; that is why it is a new metric name rather than
a continuation of news_volume_share.

Each GKG file is ~4-5 MB zipped. GDELT_SLOTS_PER_RUN (default 2) sets how many
15-minute files one run may process; with the 30-minute fetch loop, 2 keeps
up with every file (~430 MB/day), 1 samples every other file (~215 MB/day) and
gives the same shares from half the articles.
"""
from __future__ import annotations

import csv
import datetime as dt
import html
import io
import json
import os
import re
import sys
import zipfile

import requests

from common import commit, db_conn, get_logger, upsert_event, upsert_metric

log = get_logger("fetch_gdelt")

csv.field_size_limit(sys.maxsize)

LASTUPDATE = "http://data.gdeltproject.org/gdeltv2/lastupdate.txt"
FILE_URL = "http://data.gdeltproject.org/gdeltv2/{stamp}.gkg.csv.zip"
HEADERS = {"User-Agent": "european-data-project/1.0 (+https://eudataproject.com)"}
# GDELT lists a file in lastupdate.txt before the file itself can be
# downloaded, and since mid-December 2026 the gap can be longer than the time
# between our runs. Each run therefore looks back over the last few hours, and
# a recent slot that is not there yet is retried on a later run instead of
# being marked done. Only slots older than RETRY_HOURS are given up on.
SLOTS_PER_RUN = int(os.environ.get("GDELT_SLOTS_PER_RUN", "16"))
RETRY_HOURS = int(os.environ.get("GDELT_RETRY_HOURS", "12"))
# A run that downloads nothing still "succeeds", which is how two days of
# missing headlines went unflagged in December 2026. If no file at all has
# been processed for this long, the run reports an error instead, so the
# site's data-health strip shows the source as failing.
QUIET_HOURS = int(os.environ.get("GDELT_QUIET_HOURS", "3"))
MAX_EVENTS_PER_TOPIC = 40       # per run; the feed shows the newest few anyway
KEEP_DAYS = 24                  # day counters kept in the state file
# Back-fill: each run also processes a few older files, one every
# BACKFILL_STEP_HOURS, until the last BACKFILL_DAYS are covered. This filled
# the gap left by the DOC API outage and refills any later one (NAS down,
# network out) on its own. Sampled days give the same share from fewer
# articles.
BACKFILL_DAYS = int(os.environ.get("GDELT_BACKFILL_DAYS", "22"))
BACKFILL_STEP_HOURS = 2
BACKFILL_PER_RUN = int(os.environ.get("GDELT_BACKFILL_PER_RUN", "10"))
STATE_PATH = os.environ.get(
    "GDELT_STATE_PATH",
    os.path.join(os.path.dirname(__file__), "data", "gdelt_state.json"))

METRIC = "headline_share"

# GKG V2Locations use FIPS 10-4 country codes, not ISO. Europe, including
# Ukraine (UP), Moldova (MD), the Western Balkans and the UK.
EUROPE = set(
    "AU BE BU HR CY EZ DA EN FI FR GM GR HU EI IT LG LH LU MT NL PL PO RO LO SI "
    "SP SW UK NO SZ IC UP MD BO RS AL MJ MK BK KV GG LS AN MN".split())

_UA_PLACE = re.compile(r"ukrain|kyiv|kiev|kharkiv|odesa|odessa|zaporizh|dnipro|donetsk|"
                       r"kherson|sumy|lviv|luhansk|mykolaiv|chernihiv")
_UA_ATTACK = re.compile(r"strike|shell|drone|missile|attack|bomb|barrage|killed|explosion|"
                        r"air raid")
_TRUCE = re.compile(r"ceasefire|cease-fire|truce")
_BREACH = re.compile(r"violat|breach|broke|break|accus")
_MIGRATION = re.compile(r"migrant|asylum|refugee|border crossing|smuggl|small boat|"
                        r"channel crossing")
_CYBER = re.compile(r"cyber|ransomware|hacker|hacked|ddos|data breach")
# Cyber sub-topics. The retail rule exists because attacks on refrigeration
# controllers hit supermarkets in France (12 October 2026) and across Europe
# (2 November 2026); infrastructure and ransomware give it a baseline.
_CYBER_WIDE = re.compile(r"cyber|ransomware|hack|ddos|data breach|malware|breach")
_RETAIL = re.compile(r"supermarket|grocer|fridge|freezer|refrigerat|carrefour|intermarch|"
                     r"colruyt|delhaize|supervalu|monoprix|mousquetaires|mosqueteiros")
_INFRA = re.compile(r"power grid|electricity|energy|water (supply|utility|plant)|hospital|"
                    r"airport|\bports?\b|railway|\brail\b|telecom|pipeline|utilit|"
                    r"critical infrastructure")
_RANSOM = re.compile(r"ransomware")
_RETAIL_EU = re.compile(r"carrefour|intermarch|colruyt|delhaize|supervalu|monoprix|mousquetaires|mosqueteiros|ikea|coop|ica\b|kesko")
_DEFENCE = re.compile(r"defen[cs]e (spending|budget|investment)|military (spending|budget)|"
                      r"rearm")
_EU_WORD = re.compile(r"nato|europe|\beu\b")


def _in_europe(rec) -> bool:
    return bool(rec["countries"] & EUROPE)


# topic -> rule over a parsed record. Headline-only by design: GKG carries no
# article text, and a headline match is a strong signal the story is ABOUT the
# topic rather than mentioning it in passing.
TOPICS = {
    "ukraine": lambda r: bool(_UA_PLACE.search(r["t"]) and _UA_ATTACK.search(r["t"])),
    "conflict": lambda r: bool(_TRUCE.search(r["t"]) and _BREACH.search(r["t"])),
    "migration": lambda r: bool(_MIGRATION.search(r["t"])) and _in_europe(r),
    "cyber": lambda r: bool(_CYBER.search(r["t"])) and _in_europe(r),
    "defense": lambda r: bool(_DEFENCE.search(r["t"]))
                         and (bool(_EU_WORD.search(r["t"])) or _in_europe(r)),
}

# Extra cyber series, stored under the "cyber" category under their own metric
# names (no new category, so charts, accents and feeds need no changes).
CYBER_EXTRAS = {
    "retail_headline_share": lambda r: bool(_RETAIL.search(r["t"]) and _CYBER_WIDE.search(r["t"]))
                                       and (_in_europe(r) or bool(_RETAIL_EU.search(r["t"]))),
    "infra_headline_share": lambda r: bool(_INFRA.search(r["t"]) and _CYBER_WIDE.search(r["t"]))
                                      and _in_europe(r),
    "ransomware_headline_share": lambda r: bool(_RANSOM.search(r["t"])) and _in_europe(r),
}
CYBER_CATEGORY = "cyber"

# Explosions at arms, ammunition and explosives plants in Europe. Added after
# the Prva Iskra plant in Barič, Serbia, blew up on 12 December 2026; a blast at
# another defence plant in Italy followed days later. Stored under the
# "defense" category so it sits on the Defence tab.
_BLAST = re.compile(r"explosion|explod|blast|detonat")
_ARMS_PLANT = re.compile(r"factory|\bplants?\b|munition|ammunition|\barms\b|explosives|"
                         r"weapons|defen[cs]e (firm|company|industry|site)|depot|"
                         r"prva iskra|bari[cč]")
DEFENSE_EXTRAS = {
    "plant_blast_headline_share": lambda r: bool(_BLAST.search(r["t"]) and _ARMS_PLANT.search(r["t"])
                                                 and (_in_europe(r) or "bari" in r["t"]
                                                      or "prva iskra" in r["t"])),
}
DEFENSE_CATEGORY = "defense"
SCHEMA = 3   # bump to make the next run recount every file in the back-fill window

# Series stored under the "conflict" category alongside the topic share, so the
# Conflict tab can chart them against each other.
#   truce_headline_share  - any ceasefire/truce headline (talk, not just breaches)
#   strike_headline_share - Ukraine strikes/shelling, same rule as the Ukraine tab
EXTRAS = {
    "truce_headline_share": lambda r: bool(_TRUCE.search(r["t"])),
    "strike_headline_share": TOPICS["ukraine"],
}
CONFLICT_CATEGORY = "conflict"
COUNTRY_METRIC = "truce_headline_countries"

# GKG location codes are FIPS 10-4; the dashboard's country charts want ISO
# 3166 alpha-2. Only countries that plausibly appear in ceasefire stories.
FIPS_TO_ISO = {
    "US": "US", "IS": "IL", "GZ": "PS", "WE": "PS", "LE": "LB", "SY": "SY",
    "IR": "IR", "IZ": "IQ", "YM": "YE", "UP": "UA", "RS": "RU", "AM": "AM",
    "AJ": "AZ", "GG": "GE", "TU": "TR", "EG": "EG", "JO": "JO", "SA": "SA",
    "QA": "QA", "TC": "AE", "SU": "SD", "OD": "SS", "ET": "ET", "ER": "ER",
    "SO": "SO", "LY": "LY", "CG": "CD", "CF": "CG", "RW": "RW", "BY": "BI",
    "UG": "UG", "KE": "KE", "NI": "NG", "ML": "ML", "UV": "BF", "NG": "NE",
    "CD": "TD", "CM": "CM", "MZ": "MZ", "AO": "AO", "SF": "ZA", "IN": "IN",
    "PK": "PK", "AF": "AF", "CH": "CN", "TW": "TW", "KN": "KP", "KS": "KR",
    "JA": "JP", "BM": "MM", "TH": "TH", "CB": "KH", "RP": "PH", "ID": "ID",
    "BG": "BD", "VE": "VE", "CO": "CO", "MX": "MX", "BR": "BR", "HA": "HT",
    "UK": "GB", "FR": "FR", "GM": "DE", "IT": "IT", "PL": "PL", "BO": "BY",
    "MD": "MD", "RO": "RO", "HU": "HU", "SP": "ES", "BK": "BA",
    "RI": "RS", "KV": "XK", "AL": "AL", "MK": "MK", "AU": "AT", "NL": "NL",
    "BE": "BE", "GR": "GR", "CY": "CY", "EZ": "CZ", "LO": "SK", "LH": "LT",
    "LG": "LV", "EN": "EE", "FI": "FI", "SW": "SE", "NO": "NO", "EI": "IE",
    "CA": "CA", "AS": "AU",
}


_TITLE = re.compile(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", re.S)


class GdeltError(RuntimeError):
    pass


# ----------------------------------------------------------------- state ---
def _load_state() -> dict:
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    if state.get("schema") != SCHEMA:
        # New series were added; counters built before they existed would
        # undercount them, so start the window again. Shares are ratios, so
        # the existing series are unchanged by the recount.
        state = {"schema": SCHEMA}
    state.setdefault("done", [])
    state.setdefault("days", {})
    return state


def _save_state(state: dict) -> None:
    cutoff = (dt.date.today() - dt.timedelta(days=KEEP_DAYS)).isoformat()
    state["days"] = {d: v for d, v in state["days"].items() if d >= cutoff}
    # Must outlive the back-fill window, or old slots would be counted twice.
    state["done"] = sorted(state["done"])[-(96 * (KEEP_DAYS + 1)):]
    # Keys left over from the DOC API client's cooldown logic.
    for k in ("strikes", "cooldown_until", "last_ok"):
        state.pop(k, None)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_PATH)


# ----------------------------------------------------------------- fetch ---
def _latest_stamp() -> str:
    resp = requests.get(LASTUPDATE, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    for line in resp.text.splitlines():
        if line.endswith(".gkg.csv.zip"):
            return line.rsplit("/", 1)[1].split(".")[0]   # '20261009111500'
    raise GdeltError("lastupdate.txt lists no GKG file")


def _slots(latest: str, n: int) -> list[str]:
    t = dt.datetime.strptime(latest, "%Y%m%d%H%M%S")
    return [(t - dt.timedelta(minutes=15 * i)).strftime("%Y%m%d%H%M%S")
            for i in range(n)]


def _backfill_slots(latest: str, done: set) -> list[str]:
    """Older slots not yet processed, newest first, one per step."""
    t = dt.datetime.strptime(latest, "%Y%m%d%H%M%S")
    t = t.replace(minute=0, second=0) - dt.timedelta(hours=t.hour % BACKFILL_STEP_HOURS)
    out = []
    for i in range(1, BACKFILL_DAYS * 24 // BACKFILL_STEP_HOURS + 1):
        stamp = (t - dt.timedelta(hours=BACKFILL_STEP_HOURS * i)).strftime("%Y%m%d%H%M%S")
        if stamp not in done:
            out.append(stamp)
            if len(out) >= BACKFILL_PER_RUN:
                break
    return out


def _records(stamp: str):
    """Download one GKG file; None if GDELT skipped that slot (it sometimes
    does), else a generator of parsed records. Download happens here, before
    the generator, so a 404 is seen by the caller rather than swallowed."""
    resp = requests.get(FILE_URL.format(stamp=stamp), headers=HEADERS, timeout=120)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        raw = zf.read(zf.namelist()[0])
    return _parse(raw.decode("utf-8", errors="replace"))


def _parse(text: str):
    for row in csv.reader(io.StringIO(text), delimiter="\t", quoting=csv.QUOTE_NONE):
        if len(row) < 27:
            continue
        m = _TITLE.search(row[26])
        title = html.unescape(m.group(1)).strip() if m else ""
        countries = {loc.split("#")[2] for loc in row[10].split(";")
                     if loc.count("#") >= 2 and loc.split("#")[2]}
        yield {
            "date": row[1][:8],
            "domain": row[3],
            "url": row[4],
            "title": title,
            "t": title.lower(),
            "countries": countries,
        }


def _process(cur, stamp: str, days: dict) -> dict | None:
    """Count and store one 15-minute file. Counters are built locally and
    merged into `days` only once the whole file has been read, so a download
    that dies half way never leaves half-counted days behind."""
    recs = _records(stamp)
    if recs is None:
        return None
    local: dict[str, dict] = {}
    found = {k: 0 for k in TOPICS}
    stored = {k: 0 for k in TOPICS}
    total = 0
    for rec in recs:
        if not rec["url"].startswith("http"):
            continue
        total += 1
        day = local.setdefault(f"{rec['date'][:4]}-{rec['date'][4:6]}-{rec['date'][6:8]}",
                               {"total": 0})
        day["total"] += 1
        if not rec["title"]:
            continue
        for name, rule in {**EXTRAS, **CYBER_EXTRAS, **DEFENSE_EXTRAS}.items():
            if rule(rec):
                day[name] = day.get(name, 0) + 1
        if _TRUCE.search(rec["t"]):
            tc = day.setdefault("tc", {})
            for fips in rec["countries"]:
                iso = FIPS_TO_ISO.get(fips)
                if iso:
                    tc[iso] = tc.get(iso, 0) + 1
        saved = False
        for topic, rule in TOPICS.items():
            if not rule(rec):
                continue
            # An article counts toward every topic it matches, but is stored
            # once (events are unique on URL).
            day[topic] = day.get(topic, 0) + 1
            found[topic] += 1
            if not saved and stored[topic] < MAX_EVENTS_PER_TOPIC:
                upsert_event(
                    cur, source="gdelt", category=topic, external_id=rec["url"],
                    event_date=dt.datetime.strptime(rec["date"], "%Y%m%d").date(),
                    title=rec["title"][:500], url=rec["url"],
                    metadata={"domain": rec["domain"],
                              "countries": sorted(rec["countries"])[:12],
                              "via": "gkg"},
                )
                stored[topic] += 1
                saved = True
    for d, counts in local.items():
        into = days.setdefault(d, {"total": 0})
        for k, v in counts.items():
            if isinstance(v, dict):
                dest = into.setdefault(k, {})
                for kk, vv in v.items():
                    dest[kk] = dest.get(kk, 0) + vv
            else:
                into[k] = into.get(k, 0) + v
    log.info("GKG %s: %d articles; matches %s", stamp, total,
             ", ".join(f"{k}={v}" for k, v in found.items()))
    return found


def _write_shares(cur, days: dict, touched: set) -> int:
    rows = 0
    for d in sorted(touched):
        counts = days.get(d) or {}
        total = counts.get("total", 0)
        if total < 200:          # too few articles yet for a meaningful share
            continue
        day = dt.date.fromisoformat(d)
        for topic in TOPICS:
            upsert_metric(
                cur, source="gdelt", category=topic, metric_name=METRIC, country=None,
                period_start=day, period_end=day,
                value=round(100.0 * counts.get(topic, 0) / total, 4),
                unit="percent_of_english_headlines",
                metadata={"articles": total, "matches": counts.get(topic, 0),
                          "via": "gkg"},
            )
            rows += 1
        for name in EXTRAS:
            upsert_metric(
                cur, source="gdelt", category=CONFLICT_CATEGORY, metric_name=name,
                country=None, period_start=day, period_end=day,
                value=round(100.0 * counts.get(name, 0) / total, 4),
                unit="percent_of_english_headlines",
                metadata={"articles": total, "matches": counts.get(name, 0),
                          "via": "gkg"},
            )
            rows += 1
        for name in CYBER_EXTRAS:
            upsert_metric(
                cur, source="gdelt", category=CYBER_CATEGORY, metric_name=name,
                country=None, period_start=day, period_end=day,
                value=round(100.0 * counts.get(name, 0) / total, 4),
                unit="percent_of_english_headlines",
                metadata={"articles": total, "matches": counts.get(name, 0),
                          "via": "gkg"},
            )
            rows += 1
        for name in DEFENSE_EXTRAS:
            upsert_metric(
                cur, source="gdelt", category=DEFENSE_CATEGORY, metric_name=name,
                country=None, period_start=day, period_end=day,
                value=round(100.0 * counts.get(name, 0) / total, 4),
                unit="percent_of_english_headlines",
                metadata={"articles": total, "matches": counts.get(name, 0),
                          "via": "gkg"},
            )
            rows += 1
        for iso, n in (counts.get("tc") or {}).items():
            upsert_metric(
                cur, source="gdelt", category=CONFLICT_CATEGORY,
                metric_name=COUNTRY_METRIC, country=iso, period_start=day,
                period_end=day, value=n, unit="articles",
                metadata={"via": "gkg"},
            )
            rows += 1
    return rows


def run():
    state = _load_state()
    latest = _latest_stamp()
    done = set(state["done"])
    todo = [s for s in _slots(latest, SLOTS_PER_RUN) if s not in done]
    todo += [s for s in _backfill_slots(latest, done) if s not in todo]
    if not todo:
        log.info("GKG %s already processed", latest)
        return

    processed, failures = [], []
    with db_conn() as conn:
        cur = conn.cursor()
        now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
        pending = 0
        for stamp in sorted(todo):
            try:
                if _process(cur, stamp, state["days"]) is not None:
                    processed.append(stamp)
                    state["done"].append(stamp)
                    state["last_processed_at"] = now.isoformat()
                elif now - dt.datetime.strptime(stamp, "%Y%m%d%H%M%S") > dt.timedelta(hours=RETRY_HOURS):
                    state["done"].append(stamp)     # GDELT skipped it for good
                else:
                    pending += 1                    # not published yet; retry next run
                commit(conn)
            except Exception as err:
                conn.rollback()
                log.error("GKG %s failed: %s", stamp, err)
                failures.append(stamp)
        touched = {f"{s[:4]}-{s[4:6]}-{s[6:8]}" for s in processed}
        # A slot near midnight carries articles stamped the previous day.
        touched |= {(dt.date.fromisoformat(d) - dt.timedelta(days=1)).isoformat()
                    for d in touched}
        rows = _write_shares(cur, state["days"], touched & set(state["days"]))
        commit(conn)
    _save_state(state)
    log.info("processed %d GKG file(s), wrote %d share points; %d recent file(s) not yet "
             "published, will retry", len(processed), rows, pending)
    if failures and not processed:
        raise GdeltError(f"every GKG download failed: {', '.join(failures)}")
    last = state.get("last_processed_at")
    if not processed and last and now - dt.datetime.fromisoformat(last) > dt.timedelta(hours=QUIET_HOURS):
        raise GdeltError(f"no GKG file processed since {last} UTC")


if __name__ == "__main__":
    run()
