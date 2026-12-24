"""FastAPI app: extraction, carrier risk, review queue and the static UI."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from loadguard import risk
from loadguard.extract import build_card

STATIC = Path(__file__).parent / "static"
# shortcut: the demo keeps only the newest rows and has no auth; add both for real use
MAX_QUEUE = 200

# Invented carriers for the demo. They are not derived from any real company.
DEMO_CARRIERS = {
    "Demo carrier A (synthetic: small, clean record)": dict(
        inspections=4,
        states=2,
        violations=1,
        oos=0,
        driver_oos=0,
        vehicle_oos=0,
        prior_crashes=0,
        prior_fatalities=0,
        prior_injuries=0,
        years_registered=9,
    ),
    "Demo carrier B (synthetic: mid-size, mixed record)": dict(
        inspections=25,
        states=7,
        violations=48,
        oos=9,
        driver_oos=2,
        vehicle_oos=7,
        prior_crashes=1,
        prior_fatalities=0,
        prior_injuries=1,
        years_registered=4,
    ),
    "Demo carrier C (synthetic: busy, repeat crashes)": dict(
        inspections=90,
        states=18,
        violations=200,
        oos=31,
        driver_oos=8,
        vehicle_oos=23,
        prior_crashes=7,
        prior_fatalities=0,
        prior_injuries=4,
        years_registered=2,
    ),
}

app = FastAPI(title="LoadGuard", version="0.1.0")


class Email(BaseModel):
    text: str = Field(min_length=1, max_length=10_000)


class Carrier(BaseModel):
    inspections: int = Field(ge=0, le=100_000)
    states: int = Field(ge=0, le=70)
    violations: int = Field(ge=0, le=1_000_000)
    oos: int = Field(ge=0, le=1_000_000)
    driver_oos: int = Field(ge=0, le=1_000_000)
    vehicle_oos: int = Field(ge=0, le=1_000_000)
    prior_crashes: int = Field(ge=0, le=100_000)
    prior_fatalities: int = Field(ge=0, le=10_000)
    prior_injuries: int = Field(ge=0, le=100_000)
    years_registered: float | None = Field(default=None, ge=0, le=100)


class Decision(BaseModel):
    status: Literal["approved", "rejected"]


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("LOADGUARD_DB", "loadguard.db"))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS loads (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "card TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending')"
    )
    return conn


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/extract")
def extract(email: Email):
    return build_card(email.text)


@app.post("/api/risk")
def carrier_risk(carrier: Carrier):
    return risk.score(carrier.model_dump())


@app.get("/api/carriers")
def carriers():
    return DEMO_CARRIERS


@app.get("/api/model")
def model_metrics():
    return risk.metrics()


@app.post("/api/queue", status_code=201)
def enqueue(email: Email):
    # Re-extract server-side so the queue never stores client-supplied cards.
    card = build_card(email.text)
    with closing(db()) as conn, conn:
        row_id = conn.execute("INSERT INTO loads (card) VALUES (?)", [json.dumps(card)]).lastrowid
        conn.execute("DELETE FROM loads WHERE id <= ?", [row_id - MAX_QUEUE])
    return {"id": row_id}


@app.get("/api/queue")
def queue():
    with closing(db()) as conn:
        rows = conn.execute("SELECT id, card, status FROM loads ORDER BY id DESC").fetchall()
    return [{"id": i, "status": s, **json.loads(c)} for i, c, s in rows]


@app.post("/api/queue/{load_id}")
def decide(load_id: int, decision: Decision):
    with closing(db()) as conn, conn:
        changed = conn.execute(
            "UPDATE loads SET status = ? WHERE id = ?", [decision.status, load_id]
        ).rowcount
    if not changed:
        raise HTTPException(404, "No such load")
    return {"id": load_id, "status": decision.status}
