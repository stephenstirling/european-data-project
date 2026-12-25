"""Sources with daily data are not asked every half hour."""
import datetime as dt

import main as api
import pytest
import run_all

NOW = dt.datetime(2026, 12, 25, 12, tzinfo=dt.timezone.utc)


@pytest.mark.parametrize("name,status,hours_ago,wait", [
    ("entsog", "ok", 1, True), ("entsog", "ok", 7, False),
    ("entsog", "error", 1, True), ("entsog", "error", 4, False),
    ("energy-charts", "ok", 0.5, False), ("energy-charts", "error", 1, True),
    ("energy-charts", "error", 4, False), ("gdelt", "ok", 0.1, False),
])
def test_gap_between_requests(monkeypatch, name, status, hours_ago, wait):
    monkeypatch.setattr(run_all, "last_fetch", lambda s: (status, NOW - dt.timedelta(hours=hours_ago)))
    assert run_all.too_soon(name, NOW) is wait


def test_first_run_is_not_held_back(monkeypatch):
    monkeypatch.setattr(run_all, "last_fetch", lambda s: None)
    assert not run_all.too_soon("entsog", NOW)


def test_a_slower_source_is_not_reported_as_stopped():
    for name, (after_ok, _) in run_all.MIN_GAP_HOURS.items():
        assert api.IDLE_AFTER_HOURS_BY_SOURCE.get(name, api.IDLE_AFTER_HOURS) > after_ok + 1


def test_entsog_credit_has_the_date_and_address():
    ts = "2026-12-25T04:56:48+00:00"
    assert api._credit(api.PANELS["gas_route_flows"], ts) == \
        "ENTSOG TP [25-12-2026] https://transparency.entsog.eu/"
    assert "NASA Blue Marble" in api._credit(api.PANELS["gas_route_map"], ts)
    assert api._credit(api.PANELS["gas_route_flows"], None) == "ENTSOG Transparency Platform"
    assert api._credit(api.PANELS["sipri_spend"], ts) == api.PANELS["sipri_spend"]["source"]
