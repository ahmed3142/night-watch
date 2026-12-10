"""Facts a rule can read: event fields, built-ins and history features.

Rule Language §1.5 (facts), §1.6 (features) and the keyword table (§2).
A missing fact is always None.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable

from app.model import EVENT_TYPES, MONEY, MONEY_OUT, HistEvent, dhaka_dt, is_int, parse_date

log = logging.getLogger("nightwatch.facts")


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


# Which event types define each top-level field (Problem Statement §7.3). Fields an
# event type does not define are ignored even if present (§7.2: "Ignore them").
_WITH_CUSTOMER = EVENT_TYPES - {"ANALYST_VERDICT", "RULES_UPDATE", "SESSION_END", "SESSION_START"}
FIELD_TYPES: dict[str, frozenset[str]] = {
    "type": EVENT_TYPES, "customer": _WITH_CUSTOMER, "amount": MONEY, "account_id": MONEY,
    "geo": frozenset({"TRANSFER", "MFS_CASHOUT", "LOGIN"}),
    "device_id": frozenset({"TRANSFER", "LOGIN", "PASSWORD_RESET"}),
    "rail": frozenset({"TRANSFER"}), "counterparty": frozenset({"TRANSFER"}),
    "memo": frozenset({"TRANSFER", "MFS_CASHOUT"}), "agent_id": frozenset({"MFS_CASHOUT"}),
    "card_id": frozenset({"CARD_TXN"}), "merchant": frozenset({"CARD_TXN"}),
    "entry_mode": frozenset({"CARD_TXN"}), "biller_category": frozenset({"BILL_PAY"}),
    "source": frozenset({"SALARY_CREDIT"}), "source_country": frozenset({"REMITTANCE_IN"}),
    "success": frozenset({"LOGIN"}), "old_device_id": frozenset({"DEVICE_CHANGE"}),
    "new_device_id": frozenset({"DEVICE_CHANGE"}), "method": frozenset({"PASSWORD_RESET"}),
    "beneficiary": frozenset({"BENEFICIARY_ADD"}), "ref_seq": frozenset({"ANALYST_VERDICT"}),
    "verdict": frozenset({"ANALYST_VERDICT"}),
}
# Every event.* keyword of the keyword table; anything else reads as missing.
EVENT_KEYWORDS = frozenset("event." + k for k in (
    "type amount account_id geo device_id rail memo agent_id card_id entry_mode biller_category "
    "source source_country success old_device_id new_device_id method ref_seq verdict "
    "customer.id customer.segment customer.age_band customer.account_age_days "
    "customer.last_active_days customer.avg_monthly_out customer.home_geo "
    "counterparty.account_id counterparty.bank counterparty.name counterparty.first_seen "
    "merchant.id merchant.category merchant.country "
    "beneficiary.account_id beneficiary.bank beneficiary.name").split())


def _field(ev: Any, path: tuple[str, ...] | list[str]) -> Any:
    """Like _get, but only for fields the event's type defines."""
    if not isinstance(ev, dict) or not path or ev.get("type") not in FIELD_TYPES.get(path[0], ()):
        return None
    return _get(ev, path)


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
    geo = _field(ev, ("geo",))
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

# Windowed kinds: count, distinct, sum (0 when nothing counts), max (missing when nothing counts).
# Unwindowed kinds look at the latest earlier matching event: latest_field, mins_since (missing).
WINDOWED_KINDS = frozenset({"count", "distinct", "sum", "max"})
LATEST_KINDS = frozenset({"latest_field", "mins_since"})


@dataclass(frozen=True)
class FeatureSpec:
    kind: str                                  # count | distinct | sum | max | latest_field | mins_since
    types: frozenset[str]                      # event types that count
    key: str                                   # a KEY_PATHS name
    window: int | None = None                  # minutes; None for latest_field / mins_since
    include_current: bool = False              # the current event counts if it qualifies
    filter: Callable[[dict], bool] | None = None
    field: tuple[str, ...] | None = None       # distinct value / latest field path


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


def _first_seen_missing_or_null(e: dict) -> bool:
    return _get(e, ("counterparty", "first_seen")) is None


OUT4 = MONEY_OUT  # TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY
TRANSFER = _types("TRANSFER")
LOGIN = _types("LOGIN")
CARD = _types("CARD_TXN")
CASHOUT = _types("MFS_CASHOUT")


def _count(types, key, window, **kw) -> FeatureSpec:
    return FeatureSpec("count", types, key, window, **kw)


def _distinct(field, types, key, window, **kw) -> FeatureSpec:
    return FeatureSpec("distinct", types, key, window, field=tuple(field.split(".")), **kw)


def _sum(types, key, window, **kw) -> FeatureSpec:
    return FeatureSpec("sum", types, key, window, **kw)


def _max(types, key, window, **kw) -> FeatureSpec:
    return FeatureSpec("max", types, key, window, **kw)


def _latest(field, types, key) -> FeatureSpec:
    return FeatureSpec("latest_field", types, key, None, field=tuple(field.split(".")))


def _mins_since(types, key, **kw) -> FeatureSpec:
    return FeatureSpec("mins_since", types, key, None, **kw)


# Every row of the keyword table "Features", in its order. {N} rows are expanded.
FEATURES: dict[str, FeatureSpec] = {
    "f.agents_90m": _distinct("agent_id", CASHOUT, "account", 90, include_current=True),
    "f.bills_20m": _count(_types("BILL_PAY"), "account", 20),
    "f.card_30m": _count(CARD, "card", 30),
    "f.card_cnt_5m": _count(CARD, "card", 5),
    "f.card_count_10m": _count(CARD, "card", 10),
    "f.card_max_120m": _max(CARD, "card", 120, include_current=True),
    "f.card_max_30m": _max(CARD, "card", 30),
    "f.card_txn_15m": _count(CARD, "card", 15),
    "f.cash_count_60m": _count(CASHOUT, "customer", 60),
    "f.cash_max_45m": _max(CASHOUT, "account", 45),
    "f.cashouts_10m": _count(CASHOUT, "account", 10),
    "f.cp_senders_30m": _distinct("account_id", TRANSFER, "payee", 30, include_current=True),
    "f.cust_amt_60m": _sum(_types("TRANSFER", "LOGIN"), "customer", 60),
    "f.dev_big_60m": _count(_types("TRANSFER", "MFS_CASHOUT"), "device", 60,
                            filter=_amount_at_least_10000),
    "f.dev_fail_30m": _count(LOGIN, "device", 30, filter=_failed),
    "f.dev_people_60m": _distinct("customer.id", _types("LOGIN", "TRANSFER"), "device", 60),
    "f.devices_60m": _distinct("device_id", LOGIN, "customer", 60),
    "f.failed_25m": _count(LOGIN, "customer", 25, filter=_failed),
    **{f"f.failed_logins_{n}m": _count(LOGIN, "customer", n, filter=_failed)
       for n in (20, 30, 45, 60)},
    "f.last_memo": _latest("memo", TRANSFER, "account"),
    "f.last_out_memo": _latest("memo", _types("TRANSFER", "MFS_CASHOUT"), "account"),
    "f.last_reset_method": _latest("method", _types("PASSWORD_RESET"), "customer"),
    "f.mins_since_device_change": _mins_since(_types("DEVICE_CHANGE"), "customer"),
    "f.mins_since_fail": _mins_since(LOGIN, "customer", filter=_failed),
    "f.mins_since_login": _mins_since(LOGIN, "customer", filter=_succeeded),
    "f.mins_since_out": _mins_since(OUT4, "account"),
    "f.mins_since_reset": _mins_since(_types("PASSWORD_RESET"), "customer"),
    "f.mins_since_sim_swap": _mins_since(_types("SIM_SWAP"), "customer"),
    "f.new_device": _latest("new_device_id", _types("DEVICE_CHANGE"), "customer"),
    "f.out_cnt_60m": _count(OUT4, "account", 60),
    **{f"f.out_count_{n}m": _count(OUT4, "account", n) for n in (10, 15, 20, 25, 30)},
    "f.out_new_sum_90m": _sum(TRANSFER, "account", 90, filter=_first_seen_missing_or_null),
    "f.out_sum_30m_inc": _sum(OUT4, "account", 30, include_current=True),
    **{f"f.out_sum_{n}m": _sum(OUT4, "account", n) for n in (15, 30, 60, 90)},
    "f.payers_60m": _distinct("account_id", TRANSFER, "payee", 60),
    "f.senders_15m": _distinct("account_id", TRANSFER, "payee", 15, include_current=True),
    "f.senders_to_cp_60m": _distinct("account_id", TRANSFER, "payee", 60, include_current=True),
    "f.small_card_10m": _count(CARD, "card", 10, filter=_amount_at_most_100),
    "f.tr_max_60m": _max(TRANSFER, "account", 60),
}


def _tag(v: Any) -> tuple[str, Any]:
    """Distinct-set member: values of different JSON types differ (1, True, "1", 1.0)."""
    try:
        hash(v)
        return (type(v).__name__, v)
    except TypeError:
        return (type(v).__name__, repr(v))


def _feature(spec: FeatureSpec, ev: dict, t: int, history: list[HistEvent]) -> Any:
    key_path = KEY_PATHS[spec.key]
    key_value = _field(ev, key_path)
    if key_value is None:  # the current event has no value at the key -> missing
        return None

    def qualifies(e: dict) -> bool:
        return (e.get("type") in spec.types
                and _same(_field(e, key_path), key_value)
                and (spec.filter is None or spec.filter(e)))

    if spec.kind in LATEST_KINDS:  # the latest earlier matching event; no window
        for h in reversed(history):
            if qualifies(h.ev):
                if spec.kind == "mins_since":
                    return _floor_mins(t, h.t)
                return _field(h.ev, spec.field)  # absent/null there -> missing, no fallback
        return None

    lo = t - spec.window * 60
    pool = [h.ev for h in history if lo <= h.t <= t and qualifies(h.ev)]
    if spec.include_current and qualifies(ev):
        pool.append(ev)

    if spec.kind == "count":
        return len(pool)
    if spec.kind == "distinct":
        return len({_tag(v) for e in pool if (v := _field(e, spec.field)) is not None})
    amounts = [a for e in pool if is_int(a := _field(e, ("amount",)))]  # events without amount skipped
    if spec.kind == "sum":
        return sum(amounts)
    if spec.kind == "max":
        return max(amounts) if amounts else None
    raise AssertionError(f"unknown feature kind {spec.kind}")


def is_graded_fact(name: str) -> bool:
    """A built-in or a feature of the keyword table (these go in the response's facts)."""
    return isinstance(name, str) and (name in BUILTINS or name in FEATURES)


# ---------------------------------------------------------------- resolver

def _event_field(ev: dict, name: str) -> Any:
    if name not in EVENT_KEYWORDS:
        return None
    return _field(ev, name[len("event."):].split("."))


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
    """name -> value, or None when missing or undefined. Memoized per event.

    `history` is every earlier processed event in seq order. It is snapshotted here, and
    the current event object is dropped from it, so the caller may append the current
    event to its live history list before the facts are read.
    """
    history = [h for h in history if h.ev is not ev]
    cache: dict[str, Any] = {}

    def resolve(name: str) -> Any:
        try:
            return cache[name]
        except KeyError:
            pass
        except TypeError:  # unhashable name
            return None
        try:
            value = _compute(name, ev, t, history, ctx)
        except Exception:  # a fact that cannot be computed reads as missing
            log.exception("fact %s failed", name)
            value = None
        cache[name] = value
        return value

    return resolve
