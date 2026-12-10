"""Shared builders for engine / sequencer / HTTP tests (no network)."""
from __future__ import annotations

import copy
import json
import pathlib

from app.model import CompiledRule, CompiledRuleset

N0 = json.loads((pathlib.Path(__file__).parent / "fixtures" / "night0.json").read_text())
N0_EVENTS = [d["event"] for d in N0["deliveries"]]
N0_EXPECTED = {d["event"]["seq"]: (d["status"], d["body"]) for d in N0["deliveries"]}

ATO02 = {"all": [
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
    {"fact": "counterparty.is_new", "op": "eq", "value": True},
    {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
             {"fact": "f.out_count_10m", "op": "gte", "value": 1}]},
]}
ATO03 = {"all": [
    {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
]}
NIGHT0_TABLE = {
    "R-ATO-02": (ATO02, "DECLINE", "ACCOUNT_TAKEOVER", True, True),
    "R-ATO-03": (ATO03, "HOLD", "ACCOUNT_TAKEOVER", False, False),
}
ALWAYS = {"all": []}


def stub_compiler(table: dict, calls: list | None = None):
    """compile_fn that maps rule id -> (when, decision, reason, freeze, stop)."""
    async def compile_fn(raw: dict) -> CompiledRuleset:
        if calls is not None:
            calls.append(raw.get("version"))
        rules = tuple(CompiledRule(r["id"], r["priority"], r["enabled"], *table[r["id"]])
                      for r in raw["rules"])
        d = raw["default"]
        return CompiledRuleset(raw["version"], d["decision"], d["reason"], rules)
    return compile_fn


def graded_diff(body: dict, expected: dict) -> list[str]:
    return [f"{k}: got {body.get(k)!r} want {v!r}"
            for k, v in expected.items() if k != "explanation" and body.get(k) != v]


CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
        "home_geo": "Rajshahi", "account_age_days": 1000, "last_active_days": 1}


def cust(cid: str = "C-1") -> dict:
    c = copy.deepcopy(CUST)
    c["id"] = cid
    return c


def ts(hh: int, mm: int, day: int = 10, ss: int = 0) -> str:
    return f"2026-12-{day:02d}T{hh:02d}:{mm:02d}:{ss:02d}+06:00"


def rule(rid: str, prio: int = 10, enabled: bool = True) -> dict:
    return {"id": rid, "priority": prio, "enabled": enabled, "text": f"text of {rid}"}


def start(rules: list[dict], capacity: int = 5, sid: str = "S-T", gap_ms: int = 200,
          accounts=(("A-1", "C-1", 80000), ("A-2", "C-2", 1000)),
          default=("APPROVE", "NONE")) -> dict:
    return {
        "session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(22, 30), "received_at": ts(22, 30),
        "config": {
            "night_start": ts(22, 30), "night_end": ts(4, 0, day=11),
            "hold_capacity_per_hour": capacity, "gap_timeout_ms": gap_ms,
            "accounts": [{"account_id": a, "customer_id": c, "balance": b} for a, c, b in accounts],
            "rules": {"version": "T-1", "default": {"decision": default[0], "reason": default[1]},
                      "rules": rules},
        },
    }


def transfer(seq: int, when: str, amount: int, cp: str = "X-9", rail: str = "NPSB",
             acct: str = "A-1", cid: str = "C-1", sid: str = "S-T", first_seen=None) -> dict:
    return {
        "session_id": sid, "seq": seq, "type": "TRANSFER", "ts": when, "received_at": when,
        "customer": cust(cid), "account_id": acct, "amount": amount, "rail": rail,
        "device_id": "D-1", "geo": "Dhaka",
        "counterparty": {"account_id": cp, "bank": "Eastern Bank", "name": "Payee", "first_seen": first_seen},
        "memo": None,
    }


def credit(seq: int, when: str, amount: int, acct: str = "A-1", sid: str = "S-T") -> dict:
    return {"session_id": sid, "seq": seq, "type": "SALARY_CREDIT", "ts": when, "received_at": when,
            "customer": cust(), "account_id": acct, "amount": amount, "source": "ACME"}


def verdict(seq: int, when: str, ref: int, v: str, sid: str = "S-T") -> dict:
    return {"session_id": sid, "seq": seq, "type": "ANALYST_VERDICT", "ts": when, "received_at": when,
            "ref_seq": ref, "verdict": v}


def sim_swap(seq: int, when: str, sid: str = "S-T") -> dict:
    return {"session_id": sid, "seq": seq, "type": "SIM_SWAP", "ts": when, "received_at": when,
            "customer": cust()}
