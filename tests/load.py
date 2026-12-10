"""Load test: many nights at once, the way the grader runs them.

    python tests/load.py --base-url https://night-watch-production-3aad1bb7.up.railway.app --nights 20

Runs, all concurrently:
- N copies of the practice night (real English rules, out-of-order waves), each
  delivered twice per event so duplicates race the originals;
- one rush night per 5 practice nights: 30 transfers of 4,000 from an 80,000
  account, all sent at once in shuffled order (exactly 20 must be approved and
  the balance must never go negative).

Prints latency percentiles over every request and exits 1 on any wrong answer,
any 5xx, or any request slower than the grader's 8 s timeout.
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import random
import sys
import time
import uuid

import httpx

sys.path.insert(0, ".")
from tests.helpers import start, transfer, ts  # noqa: E402
from tests.replay import STAGGER_S, _groups, diff  # noqa: E402

LATENCIES: list[float] = []
LIMIT_MS = 8000


async def post(client: httpx.AsyncClient, ev: dict) -> tuple[int, dict]:
    t0 = time.perf_counter()
    r = await client.post("/decide", json=ev)
    LATENCIES.append((time.perf_counter() - t0) * 1000)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {"_raw": r.text}


async def practice_night(client: httpx.AsyncClient, night: dict, rnd: random.Random) -> list[str]:
    sid = f"LOAD-{uuid.uuid4().hex[:8]}"
    problems: list[str] = []

    async def send(d: dict, delay: float):
        await asyncio.sleep(delay)
        ev = copy.deepcopy(d["event"])
        ev["session_id"] = sid
        first, dup = await asyncio.gather(post(client, ev), post(client, ev))  # duplicate races the original
        return d, first, dup

    for kind, ds in _groups(night):
        delays = [i * STAGGER_S for i in range(len(ds))] if kind == "ooo" else [0] * len(ds)
        if kind == "ooo":
            results = await asyncio.gather(*(send(d, t) for d, t in zip(ds, delays)))
        else:
            results = [await send(d, 0) for d in ds]
        for d, (s1, b1), (s2, b2) in results:
            for s, b in ((s1, b1), (s2, b2)):
                for p in diff(s, b, d):
                    problems.append(f"{sid} seq {d['event']['seq']}: {p}")
    return problems


async def rush_night(client: httpx.AsyncClient, rnd: random.Random) -> list[str]:
    sid = f"RUSH-{uuid.uuid4().hex[:8]}"
    st = start([], sid=sid, gap_ms=1500)
    status, body = await post(client, st)
    if (status, body.get("decision")) != (200, "ACK"):
        return [f"{sid} start: {status} {body}"]
    evs = [transfer(i, ts(23, i // 60, ss=i % 60), 4000, sid=sid) for i in range(2, 32)]
    rnd.shuffle(evs)
    results = await asyncio.gather(*(post(client, e) for e in evs))
    approved = sum(1 for s, b in results if s == 200 and b.get("decision") == "APPROVE")
    problems = [f"{sid}: {s} {b}" for s, b in results if s != 200]
    if approved != 20:
        problems.append(f"{sid}: {approved} approved, expected 20")
    if any((b.get("balance_after") or 0) < 0 for _, b in results):
        problems.append(f"{sid}: negative balance")
    await post(client, {"session_id": sid, "seq": 32, "type": "SESSION_END", "ts": ts(23, 59), "received_at": ts(23, 59)})
    return problems


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p / 100 * len(xs)))]


async def run(base_url: str, nights: int, seed: int) -> int:
    rnd = random.Random(seed)
    with open("tests/fixtures/night0.json") as f:
        night = json.load(f)
    limits = httpx.Limits(max_connections=2000, max_keepalive_connections=2000)  # no client-side queueing
    async with httpx.AsyncClient(base_url=base_url, timeout=15, limits=limits) as client:
        t0 = time.perf_counter()
        jobs = [practice_night(client, night, rnd) for _ in range(nights)]
        jobs += [rush_night(client, rnd) for _ in range(max(1, nights // 5))]
        results = await asyncio.gather(*jobs)
        wall = time.perf_counter() - t0
    problems = [p for r in results for p in r]
    slow = [x for x in LATENCIES if x > LIMIT_MS]
    print(f"{len(jobs)} nights, {len(LATENCIES)} requests in {wall:.1f} s")
    print(f"latency ms: p50 {pct(LATENCIES, 50):.0f}  p95 {pct(LATENCIES, 95):.0f}  "
          f"p99 {pct(LATENCIES, 99):.0f}  max {max(LATENCIES):.0f}")
    print(f"wrong answers: {len(problems)}   over {LIMIT_MS} ms: {len(slow)}")
    for p in problems[:20]:
        print("  " + p)
    return 1 if problems or slow else 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--nights", type=int, default=20)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()
    sys.exit(asyncio.run(run(args.base_url, args.nights, args.seed)))


if __name__ == "__main__":
    main()
