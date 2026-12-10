"""Build app/seed_cache.json: rule text -> compiled rule, known good.

Sources, in order of trust:
  1. evals/compiler_cases.jsonl: hand-checked expected trees (ground truth).
  2. A running service's console (--from URL): every rule it compiled successfully.
     Never-match fallbacks are skipped; a text seen with two different trees is skipped.

The service loads this file at start, so known texts compile instantly and keep
working through an LLM outage or a lost cache after a restart.

    python tools/build_seed_cache.py [--from https://host]
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.compiler import NEVER, canonical_key, validate_output  # noqa: E402

KEYS = ("when", "decision", "reason", "freeze", "stop")


def get(url: str):
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.load(r)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="src")
    args = ap.parse_args()
    seed: dict[str, dict] = {}
    for line in (ROOT / "evals/compiler_cases.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            c = json.loads(line)
            seed[c["text"]] = validate_output({k: c["expected"][k] for k in KEYS})
    trusted = set(seed)
    harvested: dict[str, dict] = {}
    conflict: set[str] = set()
    if args.src:
        for s in get(args.src.rstrip("/") + "/api/sessions"):
            snap = get(args.src.rstrip("/") + "/api/sessions/" + urllib.request.quote(s["session_id"]))
            for rs in snap.get("rulesets", []):
                for r in rs.get("rules", []):
                    comp, text = r.get("compiled"), r.get("text")
                    if not comp or not isinstance(text, str) or not r.get("enabled", True):
                        continue
                    if comp.get("when") == NEVER or text in trusted:
                        continue
                    try:
                        out = validate_output({k: comp[k] for k in KEYS})
                    except Exception:
                        continue
                    prev = harvested.get(text)
                    if prev is not None and canonical_key(prev) != canonical_key(out):
                        conflict.add(text)
                    harvested[text] = out
    for t in conflict:
        harvested.pop(t, None)
    seed.update(harvested)
    path = ROOT / "app/seed_cache.json"
    path.write_text(json.dumps(seed, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
    print(f"{len(trusted)} eval + {len(harvested)} harvested ({len(conflict)} conflicting skipped) -> {path}")


if __name__ == "__main__":
    main()
