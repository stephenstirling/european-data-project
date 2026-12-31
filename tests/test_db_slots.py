"""The API must not ask for more database connections than its login allows."""
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "api"))
main = pytest.importorskip("main")


class FakeConn:
    open_now = 0
    most = 0
    lock = threading.Lock()

    def __init__(self, **kwargs):
        with FakeConn.lock:
            FakeConn.open_now += 1
            FakeConn.most = max(FakeConn.most, FakeConn.open_now)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        with FakeConn.lock:
            FakeConn.open_now -= 1


def test_connections_are_capped_and_closed(monkeypatch):
    for key in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.setenv(key, "x")
    monkeypatch.setattr(main.psycopg2, "connect", FakeConn, raising=False)

    def work():
        with main.get_conn():
            time.sleep(0.01)

    threads = [threading.Thread(target=work) for _ in range(60)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert FakeConn.most <= 12
    assert FakeConn.open_now == 0


def test_a_failed_query_still_closes_its_connection(monkeypatch):
    for key in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.setenv(key, "x")
    monkeypatch.setattr(main.psycopg2, "connect", FakeConn, raising=False)
    with pytest.raises(ValueError):
        with main.get_conn():
            raise ValueError
    assert FakeConn.open_now == 0
