"""HTTP surface: GET /health and POST /decide."""
from __future__ import annotations

import json
import logging
import pathlib

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse


class AsciiJSONResponse(JSONResponse):
    """JSON with every non-ASCII character escaped: the same JSON value, but a lone
    surrogate echoed from an input string can never fail to encode (a 500)."""

    def render(self, content) -> bytes:
        return json.dumps(content, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()

from app.engine import Session
from app.model import MONEY
from app.sequencer import Sequencer
from app.validate import validate_event

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("nightwatch")

app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None,
              default_response_class=AsciiJSONResponse)

SESSIONS: dict[str, Sequencer] = {}


def _reject_constant(name: str):
    raise ValueError(f"non-JSON constant {name}")


def err(status: int, code: str) -> JSONResponse:
    return AsciiJSONResponse(status_code=status, content={"error": code})


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


STATIC = pathlib.Path(__file__).parent / "static"


@app.get("/")
async def console() -> FileResponse:
    """Read-only night console (not part of the graded API)."""
    return FileResponse(STATIC / "index.html")


@app.get("/api/sessions")
async def list_sessions() -> list[dict]:
    out = []
    for sid, sq in reversed(list(SESSIONS.items())):
        tl = sq.session.timeline
        out.append({"session_id": sid, "events": len(tl),
                    "live": not any(e["type"] == "SESSION_END" for e in tl)})
    return out[:200]


@app.get("/api/sessions/{sid}")
async def session_detail(sid: str):
    sq = SESSIONS.get(sid)
    if sq is None:
        return AsciiJSONResponse(status_code=404, content={"error": "UNKNOWN_SESSION"})
    return sq.session.snapshot()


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
    return AsciiJSONResponse(status_code=status, content=body)
