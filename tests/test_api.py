import pytest
from fastapi.testclient import TestClient

from loadguard import api, risk

EMAIL = {"text": "Pickup: Dallas, TX 1/6\nDelivery: Reno, NV 1/8\nreefer 40,000 lbs $2,000"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LOADGUARD_DB", str(tmp_path / "test.db"))
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    return TestClient(api.app)


def test_ui_health_and_metrics(client):
    assert "LoadGuard" in client.get("/").text
    assert client.get("/health").json() == {"status": "ok"}
    assert 0.5 < client.get("/api/model").json()["lightgbm"]["roc_auc"] < 1


def test_extract_validates_input(client):
    assert client.post("/api/extract", json=EMAIL).json()["fields"]["origin"] == "Dallas, TX"
    assert client.post("/api/extract", json={"text": ""}).status_code == 422
    assert client.post("/api/extract", json={"text": "x" * 10_001}).status_code == 422


def test_demo_carriers_are_ordered_by_risk(client):
    scores = [
        client.post("/api/risk", json=c).json()["probability"]
        for c in client.get("/api/carriers").json().values()
    ]
    assert scores == sorted(scores) and 0 < scores[0] < scores[-1] < 1


def test_risk_validates_and_explains(client):
    carrier = next(iter(api.DEMO_CARRIERS.values()))
    body = client.post("/api/risk", json=carrier | {"years_registered": None}).json()
    assert len(body["drivers"]) == 3 and "not a judgement" in body["disclaimer"]
    assert client.post("/api/risk", json=carrier | {"inspections": -1}).status_code == 422


def test_feature_row_matches_model():
    row = risk.feature_row(next(iter(api.DEMO_CARRIERS.values())) | {"inspections": 0})
    assert len(row) == len(risk.FEATURES)
    assert risk._load()[0].num_feature() == len(risk.FEATURES)


def test_review_queue(client, monkeypatch):
    monkeypatch.setattr(api, "MAX_QUEUE", 2)
    ids = [client.post("/api/queue", json=EMAIL).json()["id"] for _ in range(3)]
    assert [r["id"] for r in client.get("/api/queue").json()] == ids[:0:-1]
    assert client.post(f"/api/queue/{ids[-1]}", json={"status": "approved"}).status_code == 200
    assert client.get("/api/queue").json()[0]["status"] == "approved"
    assert client.post("/api/queue/999", json={"status": "approved"}).status_code == 404
    assert client.post(f"/api/queue/{ids[-1]}", json={"status": "x"}).status_code == 422
