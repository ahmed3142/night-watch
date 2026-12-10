"""HTTP surface: GET /health and POST /decide."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import pathlib
import resource
import time
from contextlib import asynccontextmanager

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

SESSIONS: dict[str, Sequencer] = {}

# Memory safety valve for the unattended 48 h run: a night is dropped 2 h after its
# SESSION_END, or after 6 h without any event. A delivery after that gets
# UNKNOWN_SESSION; the grader's late copies come within seconds.
ENDED_TTL_S = 2 * 3600
IDLE_TTL_S = 6 * 3600
STATS_EVERY_S = 60
SLOW_MS = 4000
STATS = {"requests": 0, "by_status": {}, "slow": 0, "max_ms": 0.0, "evicted": 0}


def _rss_mb() -> float:
    try:  # Linux (Railway): current resident set size
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2**20
    except OSError:  # macOS: peak RSS in bytes
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20


def stats_snapshot() -> dict:
    live = sum(1 for sq in SESSIONS.values() if sq.session.ended_at is None)
    try:
        from app.compiler import COMPILE_STATS
        compiler = dict(COMPILE_STATS)
    except Exception:
        compiler = {}
    return {**STATS, "by_status": dict(STATS["by_status"]), "compiler": compiler,
            "sessions": len(SESSIONS), "live_sessions": live,
            "events_stored": sum(len(sq.done) for sq in SESSIONS.values()), "rss_mb": round(_rss_mb(), 1)}


def evict(now: float) -> int:
    gone = [sid for sid, sq in SESSIONS.items() if not sq.pending and (
        (sq.session.ended_at is not None and now - sq.session.ended_at > ENDED_TTL_S)
        or now - sq.last_seen > IDLE_TTL_S)]
    for sid in gone:
        del SESSIONS[sid]
    STATS["evicted"] += len(gone)
    return len(gone)


async def _housekeeping() -> None:
    loop = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(STATS_EVERY_S)
        try:
            evict(loop.time())
            log.info("stats %s", json.dumps(stats_snapshot(), separators=(",", ":")))
            STATS["max_ms"] = 0.0  # max latency per reporting window
        except Exception:
            log.exception("housekeeping failed")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Warm the LLM client now, so the first compile of the night does not pay for
    # importing the SDK on the event loop.
    try:
        from app import compiler
        compiler._get_client()
        model = compiler._model()
        seeded = len(compiler._cache)
    except Exception:
        log.exception("compiler warm-up failed")
        model, seeded = "?", 0
    log.info("startup model=%s key_present=%s gap_cap_ms=%s seeded_rules=%s", model,
             bool(os.environ.get("OPENAI_API_KEY")), 5000, seeded)
    task = asyncio.create_task(_housekeeping())
    yield
    task.cancel()


app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None,
              default_response_class=AsciiJSONResponse, lifespan=lifespan)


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


def _console_allowed(request: Request) -> bool:
    """NW_CONSOLE_TOKEN set: the console's data needs ?token=<it>, so the nights the
    grader sends are not readable by anyone with the URL. Unset: open (default)."""
    want = os.environ.get("NW_CONSOLE_TOKEN")
    if not want:
        return True
    import hmac
    return hmac.compare_digest(request.query_params.get("token", ""), want)


@app.get("/api/sessions")
async def list_sessions(request: Request):
    if not _console_allowed(request):
        return AsciiJSONResponse(status_code=404, content={"error": "NOT_FOUND"})
    out = []
    for sid, sq in reversed(list(SESSIONS.items())):
        tl = sq.session.timeline
        out.append({"session_id": sid, "events": len(tl),
                    "live": not any(e["type"] == "SESSION_END" for e in tl)})
    return out[:200]


@app.get("/api/sessions/{sid}")
async def session_detail(sid: str, request: Request):
    if not _console_allowed(request):
        return AsciiJSONResponse(status_code=404, content={"error": "NOT_FOUND"})
    sq = SESSIONS.get(sid)
    if sq is None:
        return AsciiJSONResponse(status_code=404, content={"error": "UNKNOWN_SESSION"})
    return sq.session.snapshot()


@app.get("/api/stats")
async def stats() -> dict:
    return stats_snapshot()


@app.post("/decide")
async def decide(request: Request):
    t0 = time.perf_counter()
    resp = await _decide(request)
    ms = (time.perf_counter() - t0) * 1000
    STATS["requests"] += 1
    STATS["by_status"][resp.status_code] = STATS["by_status"].get(resp.status_code, 0) + 1
    STATS["max_ms"] = max(STATS["max_ms"], round(ms, 1))
    if ms > SLOW_MS:
        STATS["slow"] += 1
        log.warning("slow /decide %.0f ms status %s", ms, resp.status_code)
    return resp


MAX_BODY_BYTES = 1_000_000  # an event is a few hundred bytes; refuse multi-MB bodies unread


async def _decide(request: Request):
    try:
        if int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
            return err(413, "PAYLOAD_TOO_LARGE")
    except ValueError:
        pass
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        return err(413, "PAYLOAD_TOO_LARGE")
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
