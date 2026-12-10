"""Facts a rule can read: event fields, built-ins and history features.

Rule Language §1.5 (facts), §1.6 (features) and the keyword table (§2).
A missing fact is always None.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from app.model import MONEY_OUT, HistEvent, dhaka_dt, is_int, parse_date


@dataclass
class FactContext:
    available_before: int
    confirmed_fraud: set[str]


# ---------------------------------------------------------------- helpers

def _get(obj: Any, path: tuple[str, ...] | list[str]) -> Any:
    """Walk a dotted path through objects. Absent, null or through a non-object -> None."""
    cur = obj
    for part in path:
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _same(a: Any, b: Any) -> bool:
    """JSON equality: same type and equal (so True != 1)."""
    return a is not None and type(a) is type(b) and a == b


def _floor_mins(t: int, t_past: int) -> int:
    return (t - t_past) // 60


# ---------------------------------------------------------------- built-ins

def _money_out(ev: dict) -> bool:
    return ev.get("type") in MONEY_OUT


def _transfer(ev: dict) -> bool:
    return ev.get("type") == "TRANSFER"


def _b_balance(ev, t, history, ctx):
    return ctx.available_before if _money_out(ev) else None


def _b_hour(ev, t, history, ctx):
    return dhaka_dt(t).hour if _money_out(ev) else None


def _b_geo_is_home(ev, t, history, ctx):
    geo = ev.get("geo")
    if not _money_out(ev) or geo is None:
        return None
    return _same(geo, _get(ev, ("customer", "home_geo")))


def _b_amount_pct(ev, t, history, ctx):
    if not _money_out(ev):
        return None
    amount, avg = ev.get("amount"), _get(ev, ("customer", "avg_monthly_out"))
    if not is_int(amount) or not is_int(avg):
        return None
    return amount * 100 // max(1, avg)


def _b_is_new(ev, t, history, ctx):
    if not _transfer(ev) or not isinstance(ev.get("counterparty"), dict):
        return None
    return _get(ev, ("counterparty", "first_seen")) is None


def _b_first_seen_days(ev, t, history, ctx):
    if not _transfer(ev):
        return None
    first_seen = _get(ev, ("counterparty", "first_seen"))
    if first_seen is None:
        return None
    try:
        first = parse_date(first_seen).date()
    except ValueError:
        return None
    return (dhaka_dt(t).date() - first).days


def _b_confirmed_fraud(ev, t, history, ctx):
    if not _transfer(ev):
        return None
    payee = _get(ev, ("counterparty", "account_id"))
    if not isinstance(payee, str):
        return None
    return payee in ctx.confirmed_fraud


def _b_mins_since_beneficiary_add(ev, t, history, ctx):
    if not _transfer(ev):
        return None
    cid = _get(ev, ("customer", "id"))
    payee = _get(ev, ("counterparty", "account_id"))
    if cid is None or payee is None:
        return None
    for h in reversed(history):
        e = h.ev
        if (e.get("type") == "BENEFICIARY_ADD"
                and _same(_get(e, ("customer", "id")), cid)
                and _same(_get(e, ("beneficiary", "account_id")), payee)):
            return _floor_mins(t, h.t)
    return None


BUILTINS: dict[str, Callable[[dict, int, list[HistEvent], FactContext], Any]] = {
    "account.balance": _b_balance,
    "txn.hour": _b_hour,
    "txn.geo_is_home": _b_geo_is_home,
    "txn.amount_pct_of_monthly_avg": _b_amount_pct,
    "counterparty.is_new": _b_is_new,
    "counterparty.first_seen_days": _b_first_seen_days,
    "counterparty.confirmed_fraud": _b_confirmed_fraud,
    "counterparty.mins_since_beneficiary_add": _b_mins_since_beneficiary_add,
}


# ---------------------------------------------------------------- resolver

def _event_field(ev: dict, name: str) -> Any:
    parts = name[len("event."):].split(".")
    if any(p == "" for p in parts):
        return None
    return _get(ev, parts)


def _compute(name: Any, ev: dict, t: int, history: list[HistEvent], ctx: FactContext) -> Any:
    if not isinstance(name, str):
        return None
    if name.startswith("event."):
        return _event_field(ev, name)
    builtin = BUILTINS.get(name)
    if builtin is not None:
        return builtin(ev, t, history, ctx)
    return None


def make_resolver(ev: dict, t: int, history: list[HistEvent], ctx: FactContext) -> Callable[[str], Any]:
    """name -> value, or None when missing or undefined. Memoized per event."""
    cache: dict[str, Any] = {}

    def resolve(name: str) -> Any:
        try:
            return cache[name]
        except KeyError:
            pass
        except TypeError:  # unhashable name
            return None
        value = _compute(name, ev, t, history, ctx)
        cache[name] = value
        return value

    return resolve
