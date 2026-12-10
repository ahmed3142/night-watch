"""Event validation (Problem Statement §7, §8.4).

`validate_event(obj)` returns "MISSING_FIELD", "INVALID_FIELD", "UNKNOWN_TYPE" or None.
It checks shape only: no session or account lookups.

Every type is described by a table of `Field(name, check, presence)`:
- REQUIRED: absent or null -> MISSING_FIELD.
- OPTIONAL: absent or null is fine (memo).
- NULLABLE: the key must be present (absent -> MISSING_FIELD), but null is fine (first_seen).
A present, non-null value goes to `check`, which returns None or an error code.
Unknown extra fields are ignored.
"""
from __future__ import annotations

from typing import Any, Callable, NamedTuple

from app.model import EVENT_TYPES, is_int, parse_date, parse_ts

MISSING = "MISSING_FIELD"
INVALID = "INVALID_FIELD"
UNKNOWN_TYPE = "UNKNOWN_TYPE"

REQUIRED, OPTIONAL, NULLABLE = "required", "optional", "nullable"

Check = Callable[[Any], "str | None"]


class Field(NamedTuple):
    name: str
    check: Check
    presence: str = REQUIRED


def req(name: str, check: Check) -> Field:
    return Field(name, check, REQUIRED)


def opt(name: str, check: Check) -> Field:
    return Field(name, check, OPTIONAL)


def nullable(name: str, check: Check) -> Field:
    return Field(name, check, NULLABLE)


# ---- value checkers: each gets a non-null value, returns None or an error code ----

def _pred(ok: Callable[[Any], bool]) -> Check:
    return lambda v: None if ok(v) else INVALID


def _is_ts(v) -> bool:
    if not isinstance(v, str) or not v.isascii():
        return False
    try:
        parse_ts(v)
    except ValueError:
        return False
    return True


def _is_date(v) -> bool:
    # isascii(): the shared regex uses \d, which also matches non-ASCII digits.
    if not isinstance(v, str) or not v.isascii():
        return False
    try:
        parse_date(v)
    except ValueError:
        return False
    return True


STR = _pred(lambda v: isinstance(v, str))
BOOL = _pred(lambda v: isinstance(v, bool))
INT_GE0 = _pred(lambda v: is_int(v) and v >= 0)
INT_GT0 = _pred(lambda v: is_int(v) and v > 0)
TS = _pred(_is_ts)
DATE = _pred(_is_date)
OBJECT = _pred(lambda v: isinstance(v, dict))


def enum(*values: str) -> Check:
    allowed = frozenset(values)
    return _pred(lambda v: isinstance(v, str) and v in allowed)


def block(fields: tuple[Field, ...]) -> Check:
    """A nested object validated field by field. Not an object -> INVALID_FIELD."""
    def check(v):
        if not isinstance(v, dict):
            return INVALID
        return check_fields(v, fields)
    check.fields = fields  # the listed sub-fields, for the duplicate fingerprint
    return check


def list_of(item: Check) -> Check:
    """A JSON array whose every element passes `item`. A null element is INVALID_FIELD."""
    def check(v):
        if not isinstance(v, list):
            return INVALID
        for x in v:
            err = INVALID if x is None else item(x)
            if err:
                return err
        return None
    return check


def check_fields(obj: dict, fields: tuple[Field, ...]) -> str | None:
    for f in fields:
        if f.name not in obj:
            if f.presence == OPTIONAL:
                continue
            return MISSING
        v = obj[f.name]
        if v is None:
            if f.presence == REQUIRED:
                return MISSING
            continue
        err = f.check(v)
        if err:
            return err
    return None


# ---- blocks (§7.5, §7.6, §7.7) ----

CUSTOMER = block((
    req("id", STR),
    req("segment", enum("STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL")),
    req("age_band", enum("18-25", "26-35", "36-45", "46-59", "60+")),
    req("account_age_days", INT_GE0),
    req("last_active_days", INT_GE0),
    req("avg_monthly_out", INT_GE0),
    req("home_geo", STR),
))

COUNTERPARTY = block((
    req("account_id", STR),
    req("bank", STR),
    req("name", STR),
    nullable("first_seen", DATE),
))

MERCHANT = block((
    req("id", STR),
    req("category", STR),
    req("country", STR),
))

BENEFICIARY = block((
    req("account_id", STR),
    req("bank", STR),
    req("name", STR),
))

ACCOUNT = block((
    req("account_id", STR),
    req("customer_id", STR),
    req("balance", INT_GE0),
))

CONFIG = block((
    req("night_start", TS),
    req("night_end", TS),
    req("hold_capacity_per_hour", INT_GE0),
    req("gap_timeout_ms", INT_GT0),
    req("accounts", list_of(ACCOUNT)),
    req("rules", OBJECT),  # the English ruleset itself is the compiler's business
))

# ---- envelope (§7.2) and per-type fields (§7.3, §7.4) ----

ENVELOPE_PRESENT = ("session_id", "seq", "type", "ts", "received_at")
ENVELOPE = (
    req("session_id", STR),
    req("seq", INT_GT0),
    req("ts", TS),
    req("received_at", TS),
)

_CUST = req("customer", CUSTOMER)
_ACCT = req("account_id", STR)
_AMT = req("amount", INT_GT0)

TYPE_FIELDS: dict[str, tuple[Field, ...]] = {
    "ANALYST_VERDICT": (req("ref_seq", INT_GT0), req("verdict", enum("FRAUD", "LEGIT"))),
    "BENEFICIARY_ADD": (_CUST, req("beneficiary", BENEFICIARY)),
    "BILL_PAY": (_CUST, _ACCT, _AMT, req("biller_category", STR)),
    "CARD_TXN": (_CUST, _ACCT, _AMT, req("card_id", STR), req("merchant", MERCHANT),
                 req("entry_mode", enum("ONLINE", "POS"))),
    "DEVICE_CHANGE": (_CUST, req("old_device_id", STR), req("new_device_id", STR)),
    "LOGIN": (_CUST, req("device_id", STR), req("geo", STR), req("success", BOOL)),
    "MFS_CASHOUT": (_CUST, _ACCT, _AMT, req("agent_id", STR), req("geo", STR), opt("memo", STR)),
    "PASSWORD_RESET": (_CUST, req("device_id", STR), req("method", STR)),
    "REMITTANCE_IN": (_CUST, _ACCT, _AMT, req("source_country", STR)),
    "RULES_UPDATE": (req("rules", OBJECT),),
    "SALARY_CREDIT": (_CUST, _ACCT, _AMT, req("source", STR)),
    "SESSION_END": (),
    "SESSION_START": (req("config", CONFIG),),
    "SIM_SWAP": (_CUST,),
    "TRANSFER": (_CUST, _ACCT, _AMT, req("rail", enum("NPSB", "BEFTN", "RTGS", "INTERNAL")),
                 req("device_id", STR), req("geo", STR), req("counterparty", COUNTERPARTY),
                 opt("memo", STR)),
}
assert set(TYPE_FIELDS) == EVENT_TYPES


def validate_event(obj: dict) -> str | None:
    if not isinstance(obj, dict):
        return INVALID
    # 1. Envelope presence first, so a missing/null `type` is MISSING_FIELD.
    for name in ENVELOPE_PRESENT:
        if obj.get(name) is None:
            return MISSING
    # 2. Type: anything that is not a known type string (including non-strings).
    t = obj["type"]
    if not isinstance(t, str) or t not in EVENT_TYPES:
        return UNKNOWN_TYPE
    # 3. Envelope values, then received_at >= ts.
    err = check_fields(obj, ENVELOPE)
    if err:
        return err
    if parse_ts(obj["received_at"]) < parse_ts(obj["ts"]):
        return INVALID
    # 4. The type's own fields.
    return check_fields(obj, TYPE_FIELDS[t])
