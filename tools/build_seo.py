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

from topics import TOPICS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API_DIR = os.path.join(ROOT, "api")
INDEX = os.path.join(ROOT, "web", "index.html")
# Topic pages are plain static files, so unlike index.html their address is
# written in here. Set SITE_URL when building them for another domain.
SITE_URL = os.environ.get("SITE_URL", "https://eudataproject.com").rstrip("/")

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


# Reuse terms for each publisher, read on 2026-12-25 at the address given. A
# panel whose source is not listed here, or that combines sources, points at the
# site's own Sources table instead. Never add a licence that has not been read:
# "free to download" is not the same as openly licensed.
SOURCES_TERMS = "__SITE_URL__/#sources"
LICENSE_BY_SOURCE = {
    "energy-charts": "https://creativecommons.org/licenses/by/4.0/",
    "unhcr": "https://creativecommons.org/licenses/by/4.0/",
    "eurostat": "https://ec.europa.eu/eurostat/web/main/help/copyright-notice",
    "gdelt": "https://www.gdeltproject.org/about.html",
    "gie-agsi": "https://iip.gie.eu/data-usage",
    "sipri": "https://www.sipri.org/about/terms-and-conditions",
}
SOURCE_LABEL = {"energy-charts": "Energy-Charts", "unhcr": "UNHCR", "eurostat": "Eurostat",
                "gdelt": "GDELT", "gie-agsi": "GIE", "sipri": "SIPRI"}


def license_for(spec: dict) -> str:
    """The publisher's own terms, only when the panel's stated source is that publisher."""
    key = spec.get("source_key")
    if key in LICENSE_BY_SOURCE and (spec.get("source") or "").startswith(SOURCE_LABEL[key]):
        return LICENSE_BY_SOURCE[key]
    return SOURCES_TERMS


def dataset_ld(panels: dict, src: str, section: str) -> tuple[str, int]:
    """For one topic page: one schema.org Dataset per downloadable panel, so each can be found on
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
        if _section_of(src, name) != section:
            continue
        page = f"__SITE_URL__/{TOPICS[section]['slug']}/"
        entry = {
            "@type": "Dataset",
            "@id": f"{page}#dataset-{name}",
            "name": title,
            "description": " ".join(desc.split()),
            "url": page,
            "isAccessibleForFree": True,
            "license": license_for(spec),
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


def _sub(pattern: str, repl: str, text: str, count: int = 1) -> str:
    """re.sub that fails loudly, so a change to index.html cannot quietly
    produce a broken topic page."""
    out, n = re.subn(pattern, lambda _: repl, text, count=count, flags=re.S)
    if not n:
        raise SystemExit(f"build_seo: nothing in index.html matches {pattern!r}")
    return out


def topic_page(src: str, panels: dict, section: str) -> str:
    """A page of its own for one tab, cut from index.html so the two share
    their markup, styles and script."""
    import json
    t = TOPICS[section]
    e = html.escape
    url = f"__SITE_URL__/{t['slug']}/"

    body = re.search(r'<section class="block" id="' + section + r'"(.*?)</section>', src, re.S).group(0)
    intro = re.search(r'<p class="block-intro">(.*?)</p>', body, re.S).group(1).strip()
    body = _sub(r'<div class="block-head">.*?</div>', "", body)
    body = _sub(r' role="tabpanel" hidden', ' data-topic-page aria-labelledby="topic-title"', body)

    # Drop every section, then put this one back where the first was.
    first = src.index('<section class="block"')
    last = src.rindex("</section>") + len("</section>")
    page = src[:first] + body + src[last:]

    page = _sub(r"<title>.*?</title>", f"<title>{e(t['title'])}</title>", page)
    page = _sub(r'<meta name="description" content="[^"]*">',
                f'<meta name="description" content="{e(t["description"])}">', page)
    page = _sub(r'<link rel="canonical" href="[^"]*">', f'<link rel="canonical" href="{url}">', page)
    page = _sub(r'<meta property="og:url" content="[^"]*">', f'<meta property="og:url" content="{url}">', page)
    for tag in ('property="og:title"', 'name="twitter:title"'):
        page = _sub(rf'<meta {tag} content="[^"]*">', f'<meta {tag} content="{e(t["title"])}">', page)
    for tag in ('property="og:description"', 'name="twitter:description"'):
        page = _sub(rf'<meta {tag} content="[^"]*">', f'<meta {tag} content="{e(t["description"])}">', page)

    # Site-wide structured data stays on the home page; this page describes
    # itself, its place in the site and its own datasets.
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "WebPage", "@id": url, "url": url, "name": t["title"], "description": t["description"],
         "inLanguage": "en-GB", "isPartOf": {"@id": "__SITE_URL__/#website"}},
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "European Data Project", "item": "__SITE_URL__/"},
            {"@type": "ListItem", "position": 2, "name": t["h1"], "item": url}]}]}
    datasets, _ = dataset_ld(panels, src, section)
    page = _sub(r'<script type="application/ld\+json">.*?</script>',
                '<script type="application/ld+json">\n' + json.dumps(ld, ensure_ascii=False, indent=1)
                + "\n</script>\n" + datasets, page)

    # Analytics need an ID that only the entrypoint knows, and the page's
    # security policy allows inline scripts by the home page's hashes. So the
    # consent block goes, and app.js then leaves analytics off.
    page = _sub(r"<script>\s*// Google Consent Mode.*?</script>\n", "", page)

    page = _sub(r'<header class="masthead">.*?</header>', f"""<header class="masthead">
      <p class="topic-home"><a href="/">European Data Project</a></p>
      <h1 id="topic-title">{e(t['h1'])}</h1>
      <p class="standfirst">
        {intro}
      </p>
      <p class="byline">By <a href="/#about">Stephen Stirling</a></p>
    </header>""", page)

    # The menu is a set of tabs on the home page and plain links here.
    page = _sub(r' role="tablist" aria-label="Categories" aria-orientation="vertical"', ' aria-label="Categories"', page)
    page = re.sub(r' role="tab"\s+aria-controls="([^"]+)" aria-selected="false"',
                  lambda m: ' aria-current="page"' if m.group(1) == section else "", page)
    page = page.replace(f'class="rail-link" data-accent="{section}"',
                        f'class="rail-link active" data-accent="{section}"', 1)
    page = page.replace('<a class="rail-mark" href="#ukraine"', '<a class="rail-mark" href="/"')
    page = re.sub(r'href="#(?!main")', 'href="/#', page)
    page = re.sub(r'(href|src)="(?!https?:|/|#|__SITE_URL__|mailto:)', r'\1="/', page)
    return page.replace("__SITE_URL__", SITE_URL)


def write_topics(src: str, panels: dict) -> None:
    urls = []
    for section, t in TOPICS.items():
        folder = os.path.join(ROOT, "web", t["slug"])
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "index.html"), "w", encoding="utf-8") as fh:
            fh.write(topic_page(src, panels, section))
        urls.append(f"  <url><loc>{SITE_URL}/{t['slug']}/</loc></url>")
    with open(os.path.join(ROOT, "web", "sitemap-topics.xml"), "w", encoding="utf-8") as fh:
        fh.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                 '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                 + "\n".join(urls) + "\n</urlset>\n")
    print(f"wrote {len(TOPICS)} topic pages and web/sitemap-topics.xml")


def main() -> int:
    panels = load_panels()
    src = open(INDEX, encoding="utf-8").read()

    # Per-chart Dataset entries live on the topic pages. The home page keeps the
    # one entry that describes the whole collection.
    src = re.sub(re.escape(LD_START) + r".*?" + re.escape(LD_END) + r"\n?", "", src, flags=re.S)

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
    write_topics(src, panels)
    print(f"injected static content for {written}/{len(panels)} panels into web/index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
