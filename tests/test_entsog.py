"""The gas day in progress is only partly counted, so it must not be shown."""
import contextlib
import datetime as dt

import fetch_entsog
import pytest

UTC = dt.timezone.utc


@pytest.mark.parametrize("now,newest", [
    (dt.datetime(2026, 12, 25, 16, 30, tzinfo=UTC), dt.date(2026, 12, 24)),
    (dt.datetime(2026, 12, 26, 4, 59, tzinfo=UTC), dt.date(2026, 12, 24)),   # 05:59 in Brussels
    (dt.datetime(2026, 12, 26, 5, 0, tzinfo=UTC), dt.date(2026, 12, 25)),    # 06:00 in Brussels
    (dt.datetime(2026, 7, 1, 4, 0, tzinfo=UTC), dt.date(2026, 6, 30)),       # 06:00, summer time
])
def test_last_full_gas_day(now, newest):
    assert fetch_entsog.last_full_gas_day(now) == newest


def test_the_day_in_progress_is_not_stored(monkeypatch):
    newest = dt.date(2026, 12, 24)
    rows = []

    class Cur:
        def execute(self, sql, params):
            assert params == (newest,)

    class Conn:
        def cursor(self):
            return Cur()

    monkeypatch.setattr(fetch_entsog, "db_conn", lambda: contextlib.nullcontext(Conn()))
    monkeypatch.setattr(fetch_entsog, "commit", lambda conn: None)
    monkeypatch.setattr(fetch_entsog, "last_full_gas_day", lambda now: newest)
    monkeypatch.setattr(fetch_entsog, "_get", lambda *a: [])
    monkeypatch.setattr(fetch_entsog, "_series", lambda *a: {
        newest: (395.0, "Provisional"), newest + dt.timedelta(days=1): (164.0, "Provisional")})
    monkeypatch.setattr(fetch_entsog, "upsert_metric",
                        lambda cur, **r: rows.append((r["metric_name"], r["period_start"])))
    fetch_entsog.run()
    flows = [d for m, d in rows if m.startswith("entsog_flow")]
    assert flows and set(flows) == {newest}
