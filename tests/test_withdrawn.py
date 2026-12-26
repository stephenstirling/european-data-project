"""Data a publisher has asked people not to use must not leave the site."""
from pathlib import Path

import main
import run_all

ROOT = Path(__file__).resolve().parents[1]


def test_no_page_shows_a_withdrawn_panel():
    assert main.WITHDRAWN_PANELS
    for page in (ROOT / "web").glob("**/*.html"):
        text = page.read_text(encoding="utf-8")
        for key in main.WITHDRAWN_PANELS:
            assert key not in main.PANELS and key not in text, (key, page)


def test_withdrawn_sources_are_not_fetched():
    assert not main.WITHDRAWN_SOURCES & {name for name, _ in run_all.FETCHERS}
