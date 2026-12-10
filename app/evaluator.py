"""Condition evaluator and rule runner, Rule Language §1.2-1.4.

Every condition is exactly true or false; nothing here ever raises on a
malformed tree or an unknown operator, it just evaluates to False.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any, Callable

from app.model import CompiledRuleset, is_int

# How matched rules combine into one decision (spec is silent; our call).
#   SEVERITY: most severe matched decision wins (DECLINE > HOLD > APPROVE).
#   FIRST / LAST: the first / last matched rule's decision.
COMBINE_MODE = "SEVERITY"

_SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}
_GROUPS = ("all", "any", "not")

Resolve = Callable[[str], Any]


@dataclass
class RuleResult:
    decision: str
    reason_codes: list[str]
    matched_rules: list[str]
    freeze: bool


# ---- conditions -------------------------------------------------------------

def _json_type(x: Any) -> str | None:
    """The JSON scalar type of x, or None if eq/in cannot compare it."""
    if type(x) is bool:
        return "bool"
    if is_int(x):
        return "int"
    if isinstance(x, str):
        return "str"
    return None


def _same(a: Any, b: Any) -> bool:
    """a and b are the same JSON scalar type and equal."""
    t = _json_type(a)
    return t is not None and t == _json_type(b) and a == b


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def _leaf(op: str, fact: Any, value: Any) -> bool:
    if op == "is_missing":
        return fact is None
    if fact is None:
        return False
    if op in ("eq", "neq"):
        t = _json_type(fact)
        if t is None or t != _json_type(value):
            return False
        return (fact == value) if op == "eq" else (fact != value)
    if op in ("gt", "gte", "lt", "lte"):
        if not (is_int(fact) and is_int(value)):
            return False
        if op == "gt":
            return fact > value
        if op == "gte":
            return fact >= value
        if op == "lt":
            return fact < value
        return fact <= value
    if op in ("in", "not_in"):
        if type(value) is not list or _json_type(fact) is None:
            return False
        hit = any(_same(fact, e) for e in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(fact, str) or type(value) is not list:
            return False
        f = _norm(fact)
        return any(isinstance(e, str) and _norm(e) in f for e in value)
    return False


def _eval(cond: Any, resolve: Resolve) -> bool:
    if not isinstance(cond, dict):
        return False
    if "fact" in cond:
        name, op = cond.get("fact"), cond.get("op")
        if not isinstance(name, str) or not isinstance(op, str):
            return False
        try:
            fact = resolve(name)
        except Exception:
            return False
        return _leaf(op, fact, cond.get("value"))
    if "all" in cond:
        kids = cond["all"]
        return type(kids) is list and all(_eval(c, resolve) for c in kids)
    if "any" in cond:
        kids = cond["any"]
        return type(kids) is list and any(_eval(c, resolve) for c in kids)
    if "not" in cond:
        kid = cond["not"]
        return isinstance(kid, dict) and not _eval(kid, resolve)
    return False


def eval_condition(cond: dict, resolve: Resolve) -> bool:
    """Evaluate a condition tree. resolve(name) returns the fact or None if missing."""
    try:
        return _eval(cond, resolve) is True
    except Exception:  # e.g. RecursionError on a pathological tree
        return False


def leaf_facts(cond: dict) -> list[str]:
    """Every leaf fact name in cond, first-seen order, deduplicated."""
    seen: dict[str, None] = {}

    def walk(c: Any, depth: int) -> None:
        if not isinstance(c, dict) or depth > 100:
            return
        if "fact" in c:
            if isinstance(c["fact"], str):
                seen.setdefault(c["fact"], None)
            return
        for key in _GROUPS:
            if key in c:
                kids = c[key]
                if key == "not":
                    walk(kids, depth + 1)
                elif type(kids) is list:
                    for k in kids:
                        walk(k, depth + 1)
                return

    walk(cond, 0)
    return list(seen)


# ---- rules ------------------------------------------------------------------

def _combine(decisions: list[str]) -> str:
    if COMBINE_MODE == "FIRST":
        return decisions[0]
    if COMBINE_MODE == "LAST":
        return decisions[-1]
    return max(decisions, key=lambda d: _SEVERITY.get(d, -1))


def run_rules(rs: CompiledRuleset, resolve: Resolve) -> RuleResult:
    """Run the enabled rules in (priority, id) order and combine the matches."""
    rules = sorted((r for r in rs.rules if r.enabled), key=lambda r: (r.priority, r.id))
    matched = []
    for r in rules:
        if eval_condition(r.when, resolve):
            matched.append(r)
            if r.stop:
                break

    if not matched:
        return RuleResult(rs.default_decision, [rs.default_reason], [], False)

    decision = _combine([r.decision for r in matched])
    # Organizers' clarification: reasons come only from the matched rules whose
    # decision is the winning one (deduped, NONE dropped).
    reasons = list(dict.fromkeys(r.reason for r in matched
                                 if r.decision == decision and r.reason != "NONE"))
    freeze = decision == "DECLINE" and any(
        r.decision == "DECLINE" and r.freeze is True for r in matched)
    return RuleResult(
        decision=decision,
        reason_codes=reasons or ["NONE"],
        matched_rules=[r.id for r in matched],
        freeze=freeze,
    )
