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


# ---------------------------------------------------------------- features
#
# One declarative table (keyword table "Features") and one generic function.
# §1.6: a past event counts only if it has the same value as the current event at the
# key; if the current event has no value there the feature is missing; a past event
# with no value there never counts. Window W: past ts in [t - W*60, t].

KEY_PATHS: dict[str, tuple[str, ...]] = {
    "account": ("account_id",),
    "customer": ("customer", "id"),
    "card": ("card_id",),
    "device": ("device_id",),
    "payee": ("counterparty", "account_id"),
}

# Kinds with a window; the rest ("latest", "mins_since") look at the latest earlier event.
ZERO_WHEN_EMPTY = frozenset({"count"})


@dataclass(frozen=True)
class FeatureSpec:
    kind: str                                  # count | mins_since
    types: frozenset[str]
    key: str                                   # a KEY_PATHS name
    window: int | None = None                  # minutes; None for mins_since
    include_current: bool = False
    filter: Callable[[dict], bool] | None = None


def _types(*names: str) -> frozenset[str]:
    return frozenset(names)


def _failed(e: dict) -> bool:
    return e.get("success") is False


def _succeeded(e: dict) -> bool:
    return e.get("success") is True


def _amount_at_least_10000(e: dict) -> bool:
    a = e.get("amount")
    return is_int(a) and a >= 10000


def _amount_at_most_100(e: dict) -> bool:
    a = e.get("amount")
    return is_int(a) and a <= 100


OUT4 = MONEY_OUT  # TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY
LOGIN = _types("LOGIN")
CARD = _types("CARD_TXN")
CASHOUT = _types("MFS_CASHOUT")


def _count(types, key, window, **kw) -> FeatureSpec:
    return FeatureSpec("count", types, key, window, **kw)


def _mins_since(types, key, **kw) -> FeatureSpec:
    return FeatureSpec("mins_since", types, key, None, **kw)


FEATURES: dict[str, FeatureSpec] = {
    "f.bills_20m": _count(_types("BILL_PAY"), "account", 20),
    "f.card_30m": _count(CARD, "card", 30),
    "f.card_cnt_5m": _count(CARD, "card", 5),
    "f.card_count_10m": _count(CARD, "card", 10),
    "f.card_txn_15m": _count(CARD, "card", 15),
    "f.cash_count_60m": _count(CASHOUT, "customer", 60),
    "f.cashouts_10m": _count(CASHOUT, "account", 10),
    "f.dev_big_60m": _count(_types("TRANSFER", "MFS_CASHOUT"), "device", 60,
                            filter=_amount_at_least_10000),
    "f.dev_fail_30m": _count(LOGIN, "device", 30, filter=_failed),
    "f.failed_25m": _count(LOGIN, "customer", 25, filter=_failed),
    **{f"f.failed_logins_{n}m": _count(LOGIN, "customer", n, filter=_failed)
       for n in (20, 30, 45, 60)},
    "f.mins_since_device_change": _mins_since(_types("DEVICE_CHANGE"), "customer"),
    "f.mins_since_fail": _mins_since(LOGIN, "customer", filter=_failed),
    "f.mins_since_login": _mins_since(LOGIN, "customer", filter=_succeeded),
    "f.mins_since_out": _mins_since(OUT4, "account"),
    "f.mins_since_reset": _mins_since(_types("PASSWORD_RESET"), "customer"),
    "f.mins_since_sim_swap": _mins_since(_types("SIM_SWAP"), "customer"),
    "f.out_cnt_60m": _count(OUT4, "account", 60),
    **{f"f.out_count_{n}m": _count(OUT4, "account", n) for n in (10, 15, 20, 25, 30)},
    "f.small_card_10m": _count(CARD, "card", 10, filter=_amount_at_most_100),
}


def _feature(spec: FeatureSpec, ev: dict, t: int, history: list[HistEvent]) -> Any:
    key_path = KEY_PATHS[spec.key]
    key_value = _get(ev, key_path)
    if key_value is None:
        return None

    def qualifies(e: dict) -> bool:
        return (e.get("type") in spec.types
                and _same(_get(e, key_path), key_value)
                and (spec.filter is None or spec.filter(e)))

    if spec.window is None:  # the latest earlier matching event
        for h in reversed(history):
            if qualifies(h.ev):
                return _floor_mins(t, h.t)
        return None

    lo = t - spec.window * 60
    pool = [h.ev for h in history if lo <= h.t <= t and qualifies(h.ev)]
    if spec.include_current and qualifies(ev):
        pool.append(ev)
    return len(pool)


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
    spec = FEATURES.get(name)
    if spec is not None:
        return _feature(spec, ev, t, history)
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
