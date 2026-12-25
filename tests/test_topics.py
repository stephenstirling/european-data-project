"""Topic pages must match index.html and stay complete enough to be indexed."""
import json
import os
import re
import sys

import pytest
from conftest import ROOT

sys.path.insert(0, os.path.join(ROOT, "tools"))
import build_seo  # noqa: E402
from topics import TOPICS  # noqa: E402

PANELS = build_seo.load_panels()
with open(build_seo.INDEX, encoding="utf-8") as fh:
    INDEX = fh.read()


def read(section):
    path = os.path.join(ROOT, "web", TOPICS[section]["slug"], "index.html")
    with open(path, encoding="utf-8") as fh:
        return fh.read()


@pytest.mark.parametrize("section", TOPICS)
def test_topic_page_is_up_to_date(section):
    assert read(section) == build_seo.topic_page(INDEX, PANELS, section), "run tools/build_seo.py"


@pytest.mark.parametrize("section", TOPICS)
def test_topic_page_has_its_own_address_and_text(section):
    page, t = read(section), TOPICS[section]
    assert f'<link rel="canonical" href="{build_seo.SITE_URL}/{t["slug"]}/">' in page
    assert page.count("<h1") == 1
    assert "__SITE_URL__" not in page and "__GA_ID__" not in page
    assert len(t["title"]) <= 60 and len(t["description"]) <= 155
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S):
        json.loads(block)


def test_every_topic_is_linked_and_in_the_sitemap():
    with open(os.path.join(ROOT, "web", "sitemap-topics.xml"), encoding="utf-8") as fh:
        sitemap = fh.read()
    for t in TOPICS.values():
        assert f'<a href="/{t["slug"]}/" class="rail-link"' in INDEX
        assert f"/{t['slug']}/</loc>" in sitemap


def test_every_dataset_states_its_licence():
    """Google asks for one, and it must be the publisher's own terms, never a blanket CC BY."""
    import json
    import re
    from pathlib import Path
    web = Path(__file__).resolve().parents[1] / "web"
    cc_by = "https://creativecommons.org/licenses/by/4.0/"
    seen = 0
    for page in web.glob("**/index.html"):
        for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>',
                                page.read_text(encoding="utf-8"), re.S):
            data = json.loads(block)
            for entry in data.get("@graph", [data]):
                if entry.get("@type") != "Dataset":
                    continue
                seen += 1
                assert entry.get("license", "").strip(), entry["name"]
                if entry["license"] == cc_by:
                    assert entry["isBasedOn"].startswith(("Energy-Charts", "UNHCR")), entry["name"]
    assert seen > 40
