"""One failing country must not stop the electricity price update."""
import contextlib
import datetime as dt

import fetch_power
import pytest
import requests

OPEN = {"price": [1], "license_info": "CC BY 4.0 (creativecommons.org/licenses/by/4.0) from Bundesnetzagentur | SMARD.de"}


@pytest.fixture
def stored(monkeypatch):
    rows = []

    class Conn:
        def cursor(self):
            return None

    monkeypatch.setattr(fetch_power, "db_conn", lambda: contextlib.nullcontext(Conn()))
    monkeypatch.setattr(fetch_power, "commit", lambda conn: None)
    monkeypatch.setattr(fetch_power, "_remove", lambda cur, keep: None)
    monkeypatch.setattr(fetch_power, "_newest_by_country", lambda cur: {})
    monkeypatch.setattr(fetch_power, "upsert_metric", lambda cur, **row: rows.append(row["country"]))
    monkeypatch.setattr(fetch_power, "_daily_means", lambda js: {dt.date.today(): 50.0})
    monkeypatch.setattr(fetch_power.time, "sleep", lambda s: None)
    return rows


def test_a_failing_country_is_skipped(stored, monkeypatch):
    first = next(iter(fetch_power.ZONES.values()))

    def get(zone, start, end):
        if zone == first:
            raise requests.ReadTimeout("slow")
        return OPEN

    monkeypatch.setattr(fetch_power, "_get", get)
    fetch_power.run()
    assert len(stored) == len(fetch_power.ZONES) - 1


def test_an_outage_stops_early_and_is_reported(stored, monkeypatch):
    calls = []

    def get(zone, start, end):
        calls.append(zone)
        raise requests.ReadTimeout("down")

    monkeypatch.setattr(fetch_power, "_get", get)
    with pytest.raises(requests.ReadTimeout):
        fetch_power.run()
    assert len(calls) == fetch_power.MAX_FAILURES and not stored


@pytest.mark.parametrize("reply", [
    {"price": [1], "license_info": "For private and internal use only."}, {"price": [1]}])
def test_prices_without_an_open_licence_are_not_kept(stored, monkeypatch, reply):
    first = next(iter(fetch_power.ZONES.values()))
    monkeypatch.setattr(fetch_power, "_get", lambda zone, start, end: reply if zone == first else OPEN)
    fetch_power.run()
    assert next(iter(fetch_power.ZONES)) not in stored and len(stored) == len(fetch_power.ZONES) - 1
