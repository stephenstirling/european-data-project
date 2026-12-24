"""Outside input must not reach the page as markup or the database as SQL."""
import os
import re

import common
import main
import pytest
from conftest import ROOT
from fastapi.testclient import TestClient

with open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8") as fh:
    APP_JS = fh.read()


class FakeDb:
    """Stands in for the connection and cursor, and records what was run."""

    def __init__(self):
        self.calls = []

    def cursor(self, **_):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, params=()):
        self.calls.append((sql, params))

    def fetchall(self):
        return []


@pytest.fixture
def db(monkeypatch):
    fake = FakeDb()
    monkeypatch.setattr(main, "get_conn", lambda: fake)
    return fake


ATTACK = "x' OR 1=1; DROP TABLE metrics;--"


@pytest.mark.parametrize("path, field", [
    ("/api/events", "category"), ("/api/events", "country"),
    ("/api/metrics", "category"), ("/api/metrics", "metric_name"), ("/api/metrics", "country")])
def test_filters_are_parameters_not_sql(db, path, field):
    assert TestClient(main.app).get(path, params={field: ATTACK}).status_code == 200
    sql, params = db.calls[-1]
    assert ATTACK in params and "DROP TABLE" not in sql


@pytest.mark.parametrize("path, top", [("/api/events", 500), ("/api/metrics", 5000)])
def test_limits_and_bad_input_are_refused(db, path, top):
    client = TestClient(main.app)
    assert client.get(path, params={"limit": top}).status_code == 200
    for bad in ({"limit": top + 1}, {"limit": 0}, {"country": "\x00"}, {"country": "x" * 101}):
        assert client.get(path, params=bad).status_code == 422
    assert len(db.calls) == 1


def test_feed_and_panel_text_is_escaped():
    for raw in ("r.title", "r.description", "r.country", "r.url", "c.title", "c.source", "c.caveat",
                "c.measures", "f.note", "s.label", "s.note"):
        assert not re.search(r"\$\{" + re.escape(raw) + r"\s*(\}|\|\|)", APP_JS), f"{raw} goes into the page unescaped"


@pytest.mark.parametrize("clean", [common.redact, main._redact])
def test_keys_never_show_in_error_text(clean):
    for text in ("401 Client Error for url: https://api.example.org/v1?token=abc123SECRET&x=1",
                 "Max retries exceeded with url: /v1?x=1&token=abc123SECRET (Caused by timeout)",
                 "for url: https://example.org/read?key=abc123SECRET&email=abc123SECRET"):
        assert "SECRET" not in clean(text) and "[removed]" in clean(text)
    assert clean("Read timed out. (read timeout=60)") == "Read timed out. (read timeout=60)"
    assert clean(None) is None
