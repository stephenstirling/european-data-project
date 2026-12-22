"""Headline rules: what counts as a match, and what must not."""
import inspect

import fetch_gdelt
import pytest

RULE = fetch_gdelt.DEFENSE_EXTRAS["plant_blast_headline_share"]


@pytest.fixture(autouse=True)
def fake_places(monkeypatch):
    monkeypatch.setattr(fetch_gdelt, "_in_europe", lambda rec: rec["europe"])


@pytest.mark.parametrize("title,europe,expected", [
    ("massive blasts rock belgrade in defense factory explosion", True, True),
    ("death toll from prva iskra explosion rises", False, True),
    ("gas explosion destroys apartment block", True, False),
    ("power plant explosion in texas", False, False),
    ("ammunition maker reports higher profit", True, False),
])
def test_plant_blast_rule(title, europe, expected):
    assert bool(RULE({"t": title, "europe": europe})) is expected


def test_rules_are_callable_with_one_record():
    for group in (fetch_gdelt.CYBER_EXTRAS, fetch_gdelt.DEFENSE_EXTRAS):
        for rule in group.values():
            assert len(inspect.signature(rule).parameters) == 1
