"""API behaviour that does not need a database."""
import pathlib

from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


def test_health():
    assert client.get("/api/health").json()["status"] == "ok"


def test_unknown_panel_is_404():
    assert client.get("/api/chart/no_such_panel").status_code == 404


def test_api_is_read_only():
    assert client.post("/api/panels").status_code == 405


def test_every_route_and_parameter_is_documented():
    doc = (pathlib.Path(__file__).parent.parent / "docs" / "API.md").read_text(encoding="utf-8")
    for path, methods in app.openapi()["paths"].items():
        assert f"`{path}`" in doc, f"{path} is missing from docs/API.md"
        row = next(line for line in doc.splitlines() if line.startswith(f"| `{path}`"))
        for p in methods["get"].get("parameters", []):
            if p["in"] == "query":
                assert f"`{p['name']}`" in row, f"{path}: parameter {p['name']} is missing from docs/API.md"
