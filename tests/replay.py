"""Replay an organizer night file against a running service, like the grader.

    python tests/replay.py --base-url http://127.0.0.1:8000 --file tests/fixtures/night0.json

Deliveries with wave "seq" are sent one at a time. Deliveries of an "ooo" block
are sent concurrently, in the block's `order`, 30 ms apart. Every graded field
(status, decision, reason_codes, matched_rules, actions, balance_after, each
fact) is compared with the expected body. Exit code 1 on any difference.
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import sys
import time
import uuid

import httpx

STAGGER_S = 0.03


def _groups(night: dict) -> list[tuple[str, list[dict]]]:
    out: list[tuple[str, list[dict]]] = []
    for d in night["deliveries"]:
        key = d.get("wave", "seq")
        if key == "ooo" and out and out[-1][0] == "ooo" and out[-1][1][0].get("block") == d.get("block"):
            out[-1][1].append(d)
        else:
            out.append((key, [d]))
    waves = night.get("waves", [])
    ordered = []
    for kind, ds in out:
        if kind == "ooo":
            block = ds[0].get("block", 0)
            order = waves[block]["order"] if block < len(waves) else [d["event"]["seq"] for d in ds]
            by_seq = {d["event"]["seq"]: d for d in ds}
            ds = [by_seq[s] for s in order if s in by_seq] + [d for d in ds if d["event"]["seq"] not in order]
        ordered.append((kind, ds))
    return ordered


def diff(status: int, body: dict, d: dict) -> list[str]:
    out = []
    if status != d["status"]:
        out.append(f"status {status} != {d['status']}")
    for k, v in d["body"].items():
        if k == "explanation":
            continue
        if k == "facts":
            got = body.get("facts") or {}
            for fk, fv in v.items():
                if got.get(fk, "<absent>") != fv:
                    out.append(f"facts.{fk}: {got.get(fk, '<absent>')!r} != {fv!r}")
        elif body.get(k) != v:
            out.append(f"{k}: {body.get(k)!r} != {v!r}")
    return out


async def replay(base_url: str, night: dict, verbose: bool = True) -> int:
    sid = f"{night.get('night', 'N')}-{uuid.uuid4().hex[:6]}"
    failures = 0
    total = 0
    async with httpx.AsyncClient(base_url=base_url, timeout=10) as client:
        async def send(d: dict, delay: float):
            await asyncio.sleep(delay)
            ev = copy.deepcopy(d["event"])
            ev["session_id"] = sid
            t0 = time.perf_counter()
            r = await client.post("/decide", json=ev)
            ms = (time.perf_counter() - t0) * 1000
            try:
                body = r.json()
            except ValueError:
                body = {"_raw": r.text}
            return d, r.status_code, body, ms

        for kind, ds in _groups(night):
            if kind == "ooo":
                results = await asyncio.gather(*(send(d, i * STAGGER_S) for i, d in enumerate(ds)))
            else:
                results = [await send(d, 0) for d in ds]
            for d, status, body, ms in sorted(results, key=lambda r: r[0]["event"]["seq"]):
                total += 1
                problems = diff(status, body, d)
                failures += bool(problems)
                if verbose:
                    mark = "ok " if not problems else "BAD"
                    print(f"{mark} seq {d['event']['seq']:>3} {d['event']['type']:<16} {ms:7.0f} ms"
                          + ("" if not problems else "  " + "; ".join(problems)))
    print(f"{total - failures}/{total} deliveries match (session {sid})")
    return 1 if failures else 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--file", default="tests/fixtures/night0.json")
    args = ap.parse_args()
    with open(args.file) as f:
        night = json.load(f)
    sys.exit(asyncio.run(replay(args.base_url, night)))


if __name__ == "__main__":
    main()
