import json
import runpy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from loadguard import api, risk

EMAIL = {"text": "Pickup: Dallas, TX 1/6\nDelivery: Reno, NV 1/8\nreefer 40,000 lbs $2,000"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LOADGUARD_DB", str(tmp_path / "test.db"))
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    api._hits.clear()
    return TestClient(api.app)


def test_ui_health_and_metrics(client):
    assert "LoadGuard" in client.get("/").text
    assert client.get("/health").json() == {"status": "ok"}
    assert 0.5 < client.get("/api/model").json()["lightgbm"]["roc_auc"] < 1


def test_ui_assets_are_served_locally(client):
    page = client.get("/").text
    for name in ("app.css", "app.js"):
        assert f"/static/{name}" in page
        asset = client.get(f"/static/{name}").text
        assert "https://" not in asset  # no third-party fonts, scripts or trackers
    assert client.get("/static/fonts/barlow-latin-400-normal.woff2").status_code == 200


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
    body = client.post("/api/risk", json=carrier).json()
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


def test_hostile_input_is_rejected_or_handled(client):
    huge_rate = {"text": "Pickup: Dallas, TX $" + "9" * 400}
    assert client.post("/api/queue", json=huge_rate).status_code == 201
    assert client.get("/api/queue").json()[0]["fields"]["rate"] is None
    headers = {"content-type": "application/json"}
    surrogate = r'{"text": "PU Boise, ID \ud800 to"}'
    lone_surrogate = client.post("/api/queue", content=surrogate, headers=headers)
    assert lone_surrogate.status_code == 201
    too_big = client.post("/api/extract", content=b"x" * 200_000, headers=headers)
    assert too_big.status_code == 413
    unsized = client.post("/api/extract", content=iter([b"{}"]), headers=headers)
    assert unsized.status_code == 411
    assert client.post("/api/queue/" + "9" * 30, json={"status": "approved"}).status_code == 422


@pytest.mark.parametrize("path", ["/", "/static/app.js", "/api/model", "/nope"])
def test_security_headers_on_every_response(client, path):
    headers = client.get(path).headers
    for name, value in api.SECURITY_HEADERS.items():
        assert headers[name] == value
    assert "unsafe" not in headers["content-security-policy"]
    assert ("no-store" in headers.get("cache-control", "")) == path.startswith("/api/")


def test_no_page_depends_on_a_cdn(client):
    assert client.get("/docs").status_code == client.get("/redoc").status_code == 404


def test_posts_are_rate_limited(client, monkeypatch):
    monkeypatch.setattr(api, "POSTS_PER_MINUTE", 2)
    codes = [client.post("/api/extract", json=EMAIL).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    refused = client.post("/api/queue", json=EMAIL)
    assert refused.headers["retry-after"] == "60" and "x-frame-options" in refused.headers
    assert client.get("/api/queue").json() == []


def test_one_visitor_cannot_evict_another(client, monkeypatch):
    monkeypatch.setattr(api, "MAX_PER_VISITOR", 2)
    client.post("/api/queue", json=EMAIL)
    noisy = TestClient(api.app)
    for _ in range(5):
        noisy.post("/api/queue", json=EMAIL)
    assert len(noisy.get("/api/queue").json()) == 2
    assert len(client.get("/api/queue").json()) == 1


def test_served_extraction_numbers_are_measured_and_match_the_readme(client, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    root = Path(__file__).parent.parent
    script = runpy.run_path(str(root / "scripts" / "eval_extraction.py"))
    measured = {name: script["evaluate"](name) for name in script["SETS"]}
    assert client.get("/api/model").json()["extraction"] == measured
    assert json.loads(api.EXTRACTION_METRICS.read_text()) == measured
    methods = (root / "docs" / "METHODS.md").read_text(encoding="utf-8")
    for label, m in (("Development", measured["development"]), ("Held-out", measured["held_out"])):
        row = (
            f"| {label} | {m['correct']}/{m['fields']} | {m['wrong_value']} | {m['not_found']} "
            f"| {m['emails_fully_correct']}/{m['emails']} |"
        )
        assert row in methods
    readme = (root / "README.md").read_text(encoding="utf-8")
    held, dev = measured["held_out"], measured["development"]
    whole = f"({held['emails_fully_correct']}/{held['emails']} emails fully right)"
    assert f"| {held['correct']}/{held['fields']} {whole} |" in readme
    assert f"| {dev['correct']}/{dev['fields']} |" in readme
    # The UI reads the figures from the API; none may be typed into the page.
    page = client.get("/").text + client.get("/static/app.js").text
    for s in measured.values():
        assert str(s["correct"]) not in page


def test_review_queue_is_private_to_each_visitor(client):
    load_id = client.post("/api/queue", json=EMAIL).json()["id"]
    other = TestClient(api.app)
    assert other.get("/api/queue").json() == []
    assert other.post(f"/api/queue/{load_id}", json={"status": "rejected"}).status_code == 404
    assert client.get("/api/queue").json()[0]["status"] == "pending"


def test_a_non_load_is_not_queued(client):
    body = {"text": "Invoice #4521 for $2,300 is overdue. Sara, Austin, TX"}
    refused = client.post("/api/queue", json=body)
    assert refused.status_code == 422 and "does not look like a load" in refused.json()["detail"]
    assert client.get("/api/queue").json() == []


ZERO = dict.fromkeys(next(iter(api.DEMO_CARRIERS.values())), 0)


def test_no_inspections_means_no_estimate(client):
    body = client.post("/api/risk", json=ZERO).json()
    assert body["probability"] is None and body["message"].startswith("No estimate")


@pytest.mark.parametrize(
    "counts",
    [
        dict(violations=1),
        dict(inspections=1, states=2),
        dict(inspections=1, violations=500),
        dict(inspections=2, violations=1, oos=2),
        dict(inspections=2, violations=4, oos=1, driver_oos=1, vehicle_oos=1),
        dict(inspections=2, prior_injuries=1),
    ],
)
def test_impossible_counts_are_refused(client, counts):
    refused = client.post("/api/risk", json=ZERO | counts)
    assert refused.status_code == 422 and isinstance(refused.json()["detail"], str)


def test_no_verdict_is_attached_to_a_score(client):
    for counts in (dict(inspections=300, states=30), dict(inspections=3, states=1)):
        body = client.post("/api/risk", json=ZERO | counts).json()
        assert "band" not in body and "does not show a carrier is safe" in body["disclaimer"]
