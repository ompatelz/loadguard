"""FastAPI app: extraction, carrier risk, review queue and the static UI."""

import json
import os
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi import Path as PathParam
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, BeforeValidator, Field

from loadguard import risk
from loadguard.extract import MAX_BATCH, build_batch, build_card

STATIC = Path(__file__).parent / "static"
EXTRACTION_METRICS = Path(__file__).parent / "model" / "extraction_metrics.json"
# shortcut: no login and an in-memory, per-process rate limit; a cookie only separates visitors.
# Add real accounts and a shared limiter before real use.
MAX_PER_VISITOR = 20
MAX_QUEUE = 1000  # across all visitors, so disk use stays bounded
POSTS_PER_MINUTE = 60  # per client address
MAX_BODY_BYTES = 131_072  # room for 10,000 fully \u-escaped characters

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
    ),
}

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
    "font-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000",  # browsers ignore it over plain HTTP
}
_hits: dict[str, tuple[float, int]] = {}  # client address -> (window start, POSTs in window)


def over_limit(client: str) -> bool:
    now = time.monotonic()
    start, count = _hits.get(client, (now, 0))
    if now - start >= 60:
        start, count = now, 0
    if len(_hits) >= 10_000 and client not in _hits:
        _hits.clear()  # bounded memory matters more than remembering old windows
    _hits[client] = (start, count + 1)
    return count >= POSTS_PER_MINUTE


# The interactive docs pages load scripts from a CDN, so only the raw schema is served.
app = FastAPI(title="LoadGuard", version="0.1.0", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.add_middleware(GZipMiddleware, minimum_size=1000)  # innermost: the others wrap it


@app.middleware("http")
async def limit_body(request: Request, call_next):
    """Rate limit POSTs and reject oversized or unsized bodies before they are read."""
    if request.method == "POST":
        if over_limit(request.client.host if request.client else ""):
            return JSONResponse({"detail": "Too many requests"}, 429, {"Retry-After": "60"})
        length = request.headers.get("content-length", "")
        if not length.isdigit():
            return JSONResponse({"detail": "Content-Length required"}, 411)
        if int(length) > MAX_BODY_BYTES:
            return JSONResponse({"detail": "Request too large"}, 413)
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):  # added last, so it wraps everything
    response = await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def valid_utf8(text: object) -> object:
    """Lone surrogates are legal JSON but cannot be stored or sent back."""
    if not isinstance(text, str):
        return text
    return text.encode("utf-8", "replace").decode("utf-8")


class Email(BaseModel):
    text: Annotated[str, Field(min_length=1, max_length=10_000), BeforeValidator(valid_utf8)]


class Upload(BaseModel):
    name: Annotated[str, Field(max_length=200), BeforeValidator(valid_utf8)]
    text: Annotated[str, Field(max_length=MAX_BODY_BYTES), BeforeValidator(valid_utf8)]


class Batch(BaseModel):
    pasted: Annotated[str, Field(max_length=MAX_BODY_BYTES), BeforeValidator(valid_utf8)] = ""
    files: Annotated[list[Upload], Field(max_length=MAX_BATCH)] = []


def visitor(request: Request, response: Response) -> str:
    """Random per-browser id so visitors of a public demo cannot read or edit each other's queue."""
    sid = request.cookies.get("lg_session", "")
    if not 16 <= len(sid) <= 64:
        sid = secrets.token_urlsafe(24)
        secure = request.url.scheme == "https"
        response.set_cookie(
            "lg_session", sid, httponly=True, samesite="lax", max_age=86_400, secure=secure
        )
    return sid


Visitor = Annotated[str, Depends(visitor)]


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


class Decision(BaseModel):
    status: Literal["approved", "rejected"]


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(os.environ.get("LOADGUARD_DB", "loadguard.db"))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS loads (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "owner TEXT NOT NULL, card TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending')"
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


@app.post("/api/batch")
def batch(emails: Batch):
    try:
        return build_batch(emails.pasted, [f.model_dump() for f in emails.files])
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


@app.post("/api/risk")
def carrier_risk(carrier: Carrier):
    counts = carrier.model_dump()
    if problem := risk.impossible(counts):
        raise HTTPException(422, problem)
    return risk.score(counts)


@app.get("/api/carriers")
def carriers():
    return DEMO_CARRIERS


@app.get("/api/model")
def model_metrics():
    extraction = json.loads(EXTRACTION_METRICS.read_text(encoding="utf-8"))
    return risk.metrics() | {"extraction": extraction}


@app.post("/api/queue", status_code=201)
def enqueue(email: Email, owner: Visitor):
    # Re-extract server-side so the queue never stores client-supplied cards.
    card = build_card(email.text)
    if not card["is_load"]:
        raise HTTPException(422, card["flags"][0]["message"])
    with closing(db()) as conn, conn:
        row_id = conn.execute(
            "INSERT INTO loads (owner, card) VALUES (?, ?)", [owner, json.dumps(card)]
        ).lastrowid
        conn.execute(
            "DELETE FROM loads WHERE owner = ? AND id NOT IN "
            "(SELECT id FROM loads WHERE owner = ? ORDER BY id DESC LIMIT ?)",
            [owner, owner, MAX_PER_VISITOR],
        )
        conn.execute("DELETE FROM loads WHERE id <= ?", [row_id - MAX_QUEUE])
    return {"id": row_id}


@app.get("/api/queue")
def queue(owner: Visitor):
    with closing(db()) as conn:
        rows = conn.execute(
            "SELECT id, card, status FROM loads WHERE owner = ? ORDER BY id DESC", [owner]
        ).fetchall()
    return [{"id": i, "status": s, **json.loads(c)} for i, c, s in rows]


@app.post("/api/queue/{load_id}")
def decide(load_id: Annotated[int, PathParam(ge=1, le=2**62)], decision: Decision, owner: Visitor):
    with closing(db()) as conn, conn:
        changed = conn.execute(
            "UPDATE loads SET status = ? WHERE id = ? AND owner = ?",
            [decision.status, load_id, owner],
        ).rowcount
    if not changed:
        raise HTTPException(404, "No such load")
    return {"id": load_id, "status": decision.status}
