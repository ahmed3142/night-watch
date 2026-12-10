"""HTTP surface: GET /health and POST /decide."""
from __future__ import annotations

import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.model import ack_body

app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None)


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
        obj = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError):
        return err(400, "MALFORMED_JSON")
    if not isinstance(obj, dict):
        return err(400, "MALFORMED_JSON")
    return JSONResponse(status_code=200, content=ack_body())
