"""The hand-compiled CSV files: dates parse, links exist, numbers are sane."""
import csv
import datetime as dt
import os

import pytest
from conftest import ROOT

DATA = os.path.join(ROOT, "fetcher", "data")


def rows(name):
    with open(os.path.join(DATA, name), encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(line for line in fh if not line.startswith("#")))


@pytest.mark.parametrize("name", ["elections.csv", "elections_recent.csv"])
def test_elections_have_dates_countries_and_links(name):
    data = rows(name)
    assert data
    for row in data:
        dt.date.fromisoformat(row["date"])
        assert len(row["country"]) == 2
        assert row["url"].startswith("https://")


def test_casualties_are_whole_numbers_with_sources():
    data = rows("hrmmu_civilian_casualties.csv")
    months = [r["month"] for r in data]
    assert len(months) == len(set(months)), "a month appears twice"
    for row in data:
        dt.datetime.strptime(row["month"], "%Y-%m")
        assert int(row["killed"]) >= 0 and int(row["injured"]) >= 0
        assert row["source_url"].startswith("https://")


def test_nato_shares_are_plausible():
    for row in rows("nato_defence.csv"):
        if row["metric"] != "pct_gdp":
            continue
        for year, value in row.items():
            if year.isdigit() and value:
                assert 0 <= float(value) < 15, f"{row['country']} {year}"


@pytest.mark.parametrize("name", sorted(n for n in os.listdir(DATA) if n.endswith(".csv")))
def test_no_row_has_missing_or_extra_columns(name):
    """An unquoted comma shifts every later column, which breaks the row's link."""
    for row in rows(name):
        assert None not in row and None not in row.values(), row
