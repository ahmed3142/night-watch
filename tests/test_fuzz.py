"""Fuzz /decide: whatever arrives, the answer is 200/400/409/422 with a JSON object,
within the deadline. A 5xx or a hang fails every check on that event, so no input
shape may produce one."""
import asyncio
import copy
import json
import random

import httpx
import pytest

import app.engine as engine
import app.main as main
from tests.helpers import NIGHT0_TABLE, stub_compiler
from tests.test_validate import all_samples, start as valid_start

ALLOWED = {200, 400, 409, 422}
WEIRD = [None, True, False, 0, -1, 1.0, 1.5, 2**70, -(2**70), "", "x" * 300, "১২৩", "2026-12-10T23:00:00+06:00",
         "2026-13-40T99:99:99+06:00", [], [1, "a"], {}, {"a": {"b": []}}, float("1e300"), "NONE", "APPROVE",
         "TRANSFER", "A-113", "\ud800", "\u0000","é"]


def _paths(obj, prefix=()):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield prefix + (k,)
            yield from _paths(v, prefix + (k,))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield prefix + (i,)
            yield from _paths(v, prefix + (i,))


def _mutate(ev: dict, rnd: random.Random) -> dict:
    ev = copy.deepcopy(ev)
    for _ in range(rnd.randint(1, 3)):
        paths = list(_paths(ev))
        if not paths:
            break
        path = rnd.choice(paths)
        parent = ev
        for k in path[:-1]:
            parent = parent[k]
        op = rnd.random()
        if op < 0.3 and isinstance(parent, dict):
            del parent[path[-1]]
        elif op < 0.9:
            parent[path[-1]] = copy.deepcopy(rnd.choice(WEIRD))
        elif isinstance(parent, dict):
            parent["extra_" + str(rnd.randint(0, 9))] = rnd.choice(WEIRD)
    return ev


def _raw_cases(rnd: random.Random) -> list[bytes]:
    good = json.dumps(all_samples()[0]).encode()
    return [b"", b"null", b"[]", b"42", b'"str"', b"{", good[: len(good) // 2], b"\xff\xfe\x00",
            b"[" * 100000 + b"]" * 100000, b'{"a":' * 5000 + b"1" + b"}" * 5000,
            b'{"seq": NaN}', b'{"seq": Infinity}', b'{"seq": 1e999}', bytes(rnd.getrandbits(8) for _ in range(64))]


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setattr(engine, "_default_compile_fn", lambda: stub_compiler(NIGHT0_TABLE))
    main.SESSIONS.clear()
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t", timeout=10) as c:
        yield c


async def _post(c, content: bytes):
    r = await asyncio.wait_for(c.post("/decide", content=content), 8)
    assert r.status_code in ALLOWED, (r.status_code, content[:200])
    body = r.json()
    assert isinstance(body, dict) and ("error" in body or "decision" in body), body
    return r


async def test_raw_bodies_never_5xx(client):
    for content in _raw_cases(random.Random(7)):
        r = await _post(client, content)
        assert r.status_code == 400


@pytest.mark.parametrize("seed", range(4))
async def test_mutated_events_never_5xx(client, seed):
    rnd = random.Random(seed)
    st = valid_start()
    st["config"]["gap_timeout_ms"] = 20
    sid = st["session_id"]
    assert (await _post(client, json.dumps(st).encode())).status_code == 200
    samples = [e for e in all_samples() if e["type"] != "SESSION_START"]
    for i in range(300):
        ev = copy.deepcopy(rnd.choice(samples))
        ev["session_id"] = sid
        ev["seq"] = i + 2
        if rnd.random() < 0.8:
            ev = _mutate(ev, rnd)
        await _post(client, json.dumps(ev, allow_nan=True).encode())
