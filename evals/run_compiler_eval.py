"""Live eval of the rule compiler.

    python evals/run_compiler_eval.py --model gpt-4.1 --model gpt-5.4-mini@low [--samples 2]

Compiles every case through the compiler's per-rule path (cache bypassed), compares
the canonical tree (children of all/any sorted) and the outcome with the expected
answer, and prints accuracy, failures and p50/p95 latency per model. Appends a
summary to evals/results.md. Needs OPENAI_API_KEY in the environment.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import compiler  # noqa: E402

OUTCOME_KEYS = ("decision", "reason", "freeze", "stop")


def compact(x) -> str:
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def load_env(path: str) -> None:
    import os
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.removeprefix("export ").split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def pct(xs, p):
    xs = sorted(xs)
    if not xs:
        return 0.0
    k = min(len(xs) - 1, max(0, round(p / 100 * (len(xs) - 1))))
    return xs[k]


async def run_case(case, model, samples, sem):
    async with sem:
        t0 = time.perf_counter()
        res, ok = await compiler.compile_rule_text(case["text"], model=model, samples=samples, use_cache=False)
        dt = time.perf_counter() - t0
    exp = case["expected"]
    tree_ok = compiler.canonical(res["when"]) == compiler.canonical(exp["when"])
    out_ok = all(res[k] == exp[k] for k in OUTCOME_KEYS)
    return {"id": case["id"], "ok": ok and tree_ok and out_ok, "compiled": ok, "tree_ok": tree_ok,
            "out_ok": out_ok, "latency": dt, "got": res, "expected": exp}


async def run_model(cases, model, samples, concurrency):
    sem = asyncio.Semaphore(concurrency)
    try:
        return await asyncio.gather(*(run_case(c, model, samples, sem) for c in cases))
    finally:
        if compiler._client is not None:
            await compiler._client.close()
            compiler._client = None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", action="append", help="repeatable; 'name@effort' for reasoning models")
    ap.add_argument("--samples", type=int, default=1)
    ap.add_argument("--cases", default=str(ROOT / "evals" / "compiler_cases.jsonl"))
    ap.add_argument("--only", help="comma-separated case ids")
    ap.add_argument("--concurrency", type=int, default=12)
    ap.add_argument("--results", default=str(ROOT / "evals" / "results.md"))
    ap.add_argument("--env-file", help="KEY=VALUE file to load (e.g. the .env with OPENAI_API_KEY)")
    args = ap.parse_args()
    if args.env_file:
        load_env(args.env_file)
    models = args.model or ["gpt-4.1"]
    logging.basicConfig(level=logging.ERROR)

    cases = [json.loads(l) for l in Path(args.cases).read_text(encoding="utf-8").splitlines() if l.strip()]
    if args.only:
        keep = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in keep]

    lines = [f"\n## Run {datetime.now().isoformat(timespec='seconds')} "
             f"({len(cases)} cases, samples={args.samples})\n",
             "| model | accuracy | tree ok | outcome ok | compile failures | p50 s | p95 s |",
             "|---|---|---|---|---|---|---|"]
    fail_lines = []
    for model in models:
        compiler._client = None  # an AsyncOpenAI client is bound to one event loop
        results = asyncio.run(run_model(cases, model, args.samples, args.concurrency))
        n = len(results)
        acc = sum(r["ok"] for r in results)
        tree = sum(r["tree_ok"] for r in results)
        outc = sum(r["out_ok"] for r in results)
        nfail = sum(not r["compiled"] for r in results)
        lat = [r["latency"] for r in results]
        p50, p95 = pct(lat, 50), pct(lat, 95)
        print(f"\n=== {model} (samples={args.samples}): {acc}/{n} = {acc / n:.1%}  "
              f"tree {tree}/{n}  outcome {outc}/{n}  compile-fail {nfail}  "
              f"p50 {p50:.2f}s  p95 {p95:.2f}s  max {max(lat):.2f}s")
        lines.append(f"| {model} | {acc}/{n} ({acc / n:.1%}) | {tree}/{n} | {outc}/{n} | {nfail} "
                     f"| {p50:.2f} | {p95:.2f} |")
        for r in results:
            if r["ok"]:
                continue
            print(f"- FAIL {r['id']} (tree_ok={r['tree_ok']} out_ok={r['out_ok']} compiled={r['compiled']})")
            exp, got = r["expected"], r["got"]
            if not r["tree_ok"]:
                print(f"    expected: {compact(compiler.canonical(exp['when']))}")
                print(f"    got:      {compact(compiler.canonical(got['when']))}")
            if not r["out_ok"]:
                print(f"    outcome expected {[exp[k] for k in OUTCOME_KEYS]} got {[got[k] for k in OUTCOME_KEYS]}")
            fail_lines.append(f"- `{model}` {r['id']}: expected `{compact(compiler.canonical(exp['when']))}` "
                              f"got `{compact(compiler.canonical(got['when']))}`"
                              + ("" if r["out_ok"] else f" (outcome {[got[k] for k in OUTCOME_KEYS]})"))
    if fail_lines:
        lines.append("\nFailures:\n")
        lines.extend(fail_lines)
    with open(args.results, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
