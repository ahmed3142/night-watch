"""Shared constants and types for Night Watch."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

EVENT_TYPES = frozenset({
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE",
    "LOGIN", "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "RULES_UPDATE",
    "SALARY_CREDIT", "SESSION_END", "SESSION_START", "SIM_SWAP", "TRANSFER",
})
MONEY_IN = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY = MONEY_IN | MONEY_OUT

DECISIONS = frozenset({"APPROVE", "HOLD", "DECLINE"})
REASONS = frozenset({
    "ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING", "DORMANT_REACTIVATION", "NONE",
})

DHAKA = timezone(timedelta(hours=6))
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def ack_body() -> dict:
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def is_int(x) -> bool:
    """A JSON integer: int but never bool."""
    return isinstance(x, int) and not isinstance(x, bool)


def parse_ts(s) -> int:
    """Epoch seconds for 'YYYY-MM-DDTHH:MM:SS+06:00'. ValueError if malformed."""
    if not isinstance(s, str) or not _TS_RE.match(s):
        raise ValueError(f"bad timestamp: {s!r}")
    return int(datetime.fromisoformat(s).timestamp())


def parse_date(s) -> datetime:
    """A real 'YYYY-MM-DD' date. ValueError if malformed."""
    if not isinstance(s, str) or not _DATE_RE.match(s):
        raise ValueError(f"bad date: {s!r}")
    return datetime.strptime(s, "%Y-%m-%d")


def dhaka_dt(t: int) -> datetime:
    """Wall-clock time in Dhaka for epoch seconds t. Plain arithmetic, so any
    timestamp the validator accepts works (fromtimestamp fails near year 1)."""
    return (datetime(1970, 1, 1) + timedelta(seconds=t + 6 * 3600)).replace(tzinfo=DHAKA)


@dataclass(frozen=True)
class CompiledRule:
    id: str
    priority: int
    enabled: bool
    when: dict
    decision: str
    reason: str
    freeze: bool
    stop: bool


@dataclass(frozen=True)
class CompiledRuleset:
    version: str
    default_decision: str
    default_reason: str
    rules: tuple[CompiledRule, ...]
    failed: int = 0  # enabled rules that fell back to never-match; retried in the background


@dataclass(frozen=True)
class HistEvent:
    t: int
    ev: dict
