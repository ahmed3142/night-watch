"""HTTP surface: GET /health and POST /decide."""
from __future__ import annotations

import json
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.engine import Session
from app.model import MONEY
from app.sequencer import Sequencer
from app.validate import validate_event

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("nightwatch")

app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None)

SESSIONS: dict[str, Sequencer] = {}


def _reject_constant(name: str):
    raise ValueError(f"non-JSON constant {name}")


def err(status: int, code: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": code})


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        ev = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return err(400, "MALFORMED_JSON")
    if not isinstance(ev, dict):
        return err(400, "MALFORMED_JSON")

    code = validate_event(ev)
    if code is not None:
        return err(400, code)

    sid = ev["session_id"]
    seqr = SESSIONS.get(sid)
    if seqr is None:
        if ev["type"] != "SESSION_START":
            return err(400, "UNKNOWN_SESSION")
        seqr = Sequencer(Session(ev))
        SESSIONS[sid] = seqr

    session = seqr.session
    if ev["type"] in MONEY:
        if not session.has_account(ev["account_id"]):
            return err(400, "UNKNOWN_ACCOUNT")
        if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL" \
                and not session.has_account(ev["counterparty"]["account_id"]):
            return err(400, "UNKNOWN_ACCOUNT")

    status, body = await seqr.submit(ev)
    return JSONResponse(status_code=status, content=body)
