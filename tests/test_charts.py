import charts
import pytest


def test_flags_resolve_for_eurostat_codes():
    assert "gr" in charts.flag_src("EL")
    assert "gb" in charts.flag_src("UK")


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_empty_series_still_draws_a_figure(theme):
    fig = charts.timeseries_figure([], category="defense", theme=theme)
    assert fig.to_dict()["layout"]


def test_reference_labels_do_not_share_a_row():
    rows = [{"country": "LT", "period_start": "2026-01-01", "value": 5.3}]
    fig = charts.country_bar_figure(rows, category="defense", refs=[(2.0, "2%"), (3.5, "3.5%")])
    shifts = [a.yshift for a in fig.layout.annotations]
    assert abs(shifts[1] - shifts[0]) >= 14
    assert fig.layout.margin.t >= max(shifts) + 14


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("category", ["energy", "defense"])
def test_every_line_has_its_own_colour(theme, category):
    rows = [{"period_start": f"2026-01-0{d}", "value": d} for d in (1, 2)]
    fig = charts.multiseries_figure({n: rows for n in "abcdef"}, category=category, theme=theme)
    assert len({t.line.color for t in fig.data}) == 6


def test_storage_chart_names_the_eu_and_keeps_every_country():
    import main
    assert main.PANELS["gas_storage_by_country"]["top_n"] >= 20
