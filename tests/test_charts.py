import charts
import pytest


def test_flags_resolve_for_eurostat_codes():
    assert "gr" in charts.flag_src("EL")
    assert "gb" in charts.flag_src("UK")


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_empty_series_still_draws_a_figure(theme):
    fig = charts.timeseries_figure([], category="defense", theme=theme)
    assert fig.to_dict()["layout"]
