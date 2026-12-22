"""API behaviour that does not need a database."""
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


def test_health():
    assert client.get("/api/health").json()["status"] == "ok"


def test_unknown_panel_is_404():
    assert client.get("/api/chart/no_such_panel").status_code == 404


def test_api_is_read_only():
    assert client.post("/api/panels").status_code == 405
