"""Every number on the site must travel with its source and its limits."""
import os
import re

import pytest
from conftest import ROOT
from main import PANELS

with open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8") as fh:
    HTML = fh.read()


@pytest.mark.parametrize("key", sorted(PANELS))
def test_panel_states_source_meaning_and_caveat(key):
    for field in ("title", "source", "measures", "caveat"):
        assert str(PANELS[key].get(field, "")).strip(), f"{key} has no {field}"


def test_every_panel_on_the_page_is_defined():
    used = set(re.findall(r'data-panel="([a-z0-9_]+)"', HTML))
    assert used, "no panels found in index.html"
    assert used <= set(PANELS)
