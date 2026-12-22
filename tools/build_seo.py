#!/usr/bin/env python3
"""Bake panel metadata into web/index.html as static HTML.

WHY: almost all the readable content on this site is injected by JavaScript at
runtime — every panel title, description and caveat arrives from
/api/chart/{panel}. Search engines do execute JavaScript, but as a slower
second pass and less reliably than they parse HTML, and here the content also
sits inside `hidden` tab panels, which is discounted further.

The metadata is entirely static: it lives in PANELS in api/main.py and changes
only when someone edits that file. So there is no reason for a crawler to have
to run JavaScript to see it. This script reads PANELS and writes the title,
source, description and caveat into each panel div as real markup. The
frontend replaces that content when it renders the chart, so nothing is
duplicated for a human visitor — it is a progressive-enhancement baseline,
not a parallel copy to keep in sync by hand.

RUN THIS AFTER EDITING PANELS:

    python3 tools/build_seo.py

It is deliberately a manual step rather than part of the Docker build, because
the web image doesn't have the API source in its build context. The script is
idempotent: run it as often as you like.
"""
from __future__ import annotations

import html
import os
import re
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API_DIR = os.path.join(ROOT, "api")
INDEX = os.path.join(ROOT, "web", "index.html")

MARK_START = "<!-- seo:start -->"
MARK_END = "<!-- seo:end -->"


def load_panels():
    """Import PANELS without a database. main.py imports psycopg2 at module
    level and reads DB env vars, so both are stubbed — we only want the dict."""
    sys.path.insert(0, API_DIR)
    pg = types.ModuleType("psycopg2")
    pg.connect = lambda **kw: None
    extras = types.ModuleType("psycopg2.extras")
    extras.RealDictCursor = object
    pg.extras = extras
    sys.modules.setdefault("psycopg2", pg)
    sys.modules.setdefault("psycopg2.extras", extras)
    os.environ.setdefault("POSTGRES_DB", "x")
    os.environ.setdefault("POSTGRES_USER", "x")
    os.environ.setdefault("POSTGRES_PASSWORD", "x")
    import main  # noqa: E402
    return main.PANELS


def static_block(spec: dict) -> str:
    """The markup a crawler sees before JavaScript runs."""
    e = html.escape
    parts = [MARK_START,
             f'<h3 class="panel-title">{e(spec.get("title", ""))}</h3>']
    if spec.get("source"):
        parts.append(f'<p class="panel-src">Source: {e(spec["source"])}</p>')
    if spec.get("measures"):
        parts.append(f'<p class="panel-measures">{e(spec["measures"])}</p>')
    if spec.get("caveat"):
        parts.append(f'<p class="panel-caveat">{e(spec["caveat"])}</p>')
    if spec.get("cadence"):
        parts.append(f'<p class="panel-cadence">Updates: {e(spec["cadence"].lower())}</p>')
    parts.append(MARK_END)
    return "".join(parts)


LD_START = "<!-- dataset-ld:start -->"
LD_END = "<!-- dataset-ld:end -->"


def _section_of(src: str, name: str) -> str | None:
    """id of the <section> that holds a panel's div, i.e. its tab anchor."""
    at = src.find(f'data-panel="{name}"')
    if at < 0:
        return None
    m = None
    for m in re.finditer(r'<section class="block" id="([^"]+)"', src[:at]):
        pass
    return m.group(1) if m else None


def dataset_ld(panels: dict, src: str) -> str:
    """One schema.org Dataset per downloadable panel, so each can be found on
    its own in Google Dataset Search. Every entry points at the panel's own
    CSV and JSON export, which carry the same source and caveat notes."""
    import json
    graph = []
    for name, spec in panels.items():
        if not (spec.get("metric_name") or spec.get("series")
                or spec.get("kind") in ("scatter_xy", "gasmap")):
            continue
        title = spec.get("title") or name
        desc = " ".join(x for x in (spec.get("measures"), spec.get("caveat")) if x)
        if len(desc) < 50:
            continue    # Google ignores Dataset entries with a thinner description
        tab = _section_of(src, name)
        entry = {
            "@type": "Dataset",
            "@id": f"__SITE_URL__/#dataset-{name}",
            "name": title,
            "description": " ".join(desc.split()),
            "url": f"__SITE_URL__/#{tab}" if tab else "__SITE_URL__/",
            "isAccessibleForFree": True,
            "isPartOf": {"@id": "__SITE_URL__/#dataset"},
            "creator": {"@type": "Person", "name": "Stephen Stirling",
                        "url": "__SITE_URL__/#about"},
            "distribution": [
                {"@type": "DataDownload", "encodingFormat": "text/csv",
                 "contentUrl": f"__SITE_URL__/api/export/{name}?format=csv"},
                {"@type": "DataDownload", "encodingFormat": "application/json",
                 "contentUrl": f"__SITE_URL__/api/export/{name}?format=json"},
            ],
        }
        if spec.get("source"):
            entry["isBasedOn"] = spec["source"]
        graph.append(entry)
    body = json.dumps({"@context": "https://schema.org", "@graph": graph},
                      ensure_ascii=False, indent=1)
    return f'{LD_START}\n<script type="application/ld+json">\n{body}\n</script>\n{LD_END}', len(graph)


def main() -> int:
    panels = load_panels()
    src = open(INDEX, encoding="utf-8").read()

    block, n_ld = dataset_ld(panels, src)
    if LD_START in src:
        src = re.sub(re.escape(LD_START) + r".*?" + re.escape(LD_END), lambda m: block, src, flags=re.S)
    else:
        src = src.replace("</head>", block + "\n</head>", 1)
    print(f"wrote {n_ld} per-panel Dataset entries")

    written = 0
    for name, spec in panels.items():
        # Match the panel div whether it is currently empty or already carries
        # a previously generated block, so re-running replaces rather than
        # nests.
        pattern = re.compile(
            r'(<div class="panel" data-panel="' + re.escape(name) + r'"[^>]*>)(.*?)(</div>)',
            re.S)
        if not pattern.search(src):
            print(f"  ! no div found for panel '{name}' — skipped")
            continue
        src = pattern.sub(lambda m: m.group(1) + static_block(spec) + m.group(3), src, count=1)
        written += 1

    open(INDEX, "w", encoding="utf-8").write(src)
    print(f"injected static content for {written}/{len(panels)} panels into web/index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
