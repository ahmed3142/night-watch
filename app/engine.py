"""One night's bank state and the decision pipeline (Problem Statement §10)."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.evaluator import leaf_facts, run_rules
from app.facts import FactContext, is_graded_fact, make_resolver
from app.model import (
    MONEY_IN, MONEY_OUT, CompiledRuleset, HistEvent, ack_body, dhaka_dt, parse_ts,
)

log = logging.getLogger("nightwatch.engine")

CompileFn = Callable[[dict], Awaitable[CompiledRuleset]]
SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}
# A ruleset with rules that failed to compile (rate limit, outage, no credits) is
# recompiled in the background on this schedule, and swapped in once it improves,
# so one bad minute at SESSION_START does not cost the whole night.
RETRY_DELAYS_S = (2, 4, 8, 15, 30, 30, 60, 60, 120, 120)
RETRY_EVERY_S = 300      # after the ramp: keep trying until the night ends (credits may
RETRY_FOR_S = 8 * 3600   # be topped up hours later); a refused call costs nothing


@dataclass
class Account:
    account_id: str
    customer_id: str
    available: int
    frozen: bool = False


@dataclass
class Hold:
    seq: int
    account_id: str
    amount: int
    internal_to: str | None
    open: bool = True


@dataclass
class RulesetSlot:
    """A ruleset as received, plus its (possibly still running) compile."""
    seq: int
    raw: dict
    task: asyncio.Task
    fallback: CompiledRuleset  # default-only ruleset built from this raw ruleset
    compiled: CompiledRuleset | None = None
    failed: bool = False
    fact_names: list[str] = field(default_factory=list)


def _default_only(raw: Any) -> CompiledRuleset:
    raw = raw if isinstance(raw, dict) else {}
    d = raw.get("default") if isinstance(raw.get("default"), dict) else {}
    return CompiledRuleset(
        version=str(raw.get("version", "")),
        default_decision=d.get("decision") or "APPROVE",
        default_reason=d.get("reason") or "NONE",
        rules=(),
    )


def _fact_names(rs: CompiledRuleset) -> list[str]:
    names: dict[str, None] = {}
    for rule in rs.rules:
        if rule.enabled:
            for name in leaf_facts(rule.when):
                if is_graded_fact(name):
                    names[name] = None
    return list(names)


def _fmt(v: Any) -> str:
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "null"
    return str(v)


def _default_compile_fn() -> CompileFn:
    try:
        from app.compiler import compile_ruleset  # imported lazily: needs the OpenAI client
    except Exception:
        log.exception("rule compiler unavailable; rulesets fall back to their defaults")

        async def unavailable(raw: dict) -> CompiledRuleset:
            raise RuntimeError("rule compiler unavailable")
        return unavailable
    return compile_ruleset


class Session:
    """State of one simulated night. All methods run on the event loop; the
    sequencer guarantees `process` is called one event at a time, in seq order."""

    def __init__(self, start_event: dict, compile_fn: CompileFn | None = None):
        cfg = start_event["config"]
        self.session_id: str = start_event["session_id"]
        self.gap_timeout_ms: int = cfg["gap_timeout_ms"]
        self.capacity: int = cfg["hold_capacity_per_hour"]
        self.night_start: str = cfg["night_start"]
        self.night_end: str = cfg["night_end"]
        self.accounts: dict[str, Account] = {
            a["account_id"]: Account(a["account_id"], a["customer_id"], a["balance"])
            for a in cfg["accounts"]
        }
        self.history: list[HistEvent] = []
        self.processed: dict[int, dict] = {}
        self.holds: dict[int, Hold] = {}
        self.hold_count: dict[str, int] = {}
        self.confirmed_fraud: set[str] = set()
        self.timeline: list[dict] = []
        self.rulesets: list[RulesetSlot] = []
        self._prefetched: dict[int, asyncio.Task] = {}
        self.ended_at: float | None = None  # loop time of SESSION_END, for eviction
        self._compile_fn = compile_fn or _default_compile_fn()
        self._retries: set[asyncio.Task] = set()  # strong references to recompile tasks
        self._install_ruleset(start_event["seq"], cfg["rules"], fallback=_default_only(cfg["rules"]))

    # ---------------------------------------------------------------- rules
    def _install_ruleset(self, seq: int, raw: dict, fallback: CompiledRuleset) -> None:
        task = self._prefetched.pop(seq, None) or asyncio.get_running_loop().create_task(self._compile(raw))
        slot = RulesetSlot(seq=seq, raw=raw, task=task, fallback=fallback)
        task.add_done_callback(lambda t, s=slot: self._on_compiled(s, t))
        self.rulesets.append(slot)

    def prefetch(self, seq: int, raw: dict) -> None:
        """Start compiling a RULES_UPDATE as soon as it arrives; _install_ruleset
        adopts the task when the update's turn comes."""
        if seq not in self._prefetched:
            self._prefetched[seq] = asyncio.get_running_loop().create_task(self._compile(raw))

    async def _compile(self, raw: dict) -> CompiledRuleset:
        # Inside the task, so even a compile_fn that raises before awaiting
        # lands in _on_compiled instead of failing the request.
        return await self._compile_fn(raw)

    def _on_compiled(self, slot: RulesetSlot, task: asyncio.Task) -> None:
        if slot.compiled is not None or slot.failed:
            return
        if task.cancelled() or task.exception() is not None:
            log.error("compile failed for %s seq %s: %r", self.session_id, slot.seq,
                      None if task.cancelled() else task.exception())
            if slot is self.rulesets[0]:
                # Rule Language §1.8: a failed SESSION_START leaves only the default
                slot.compiled = slot.fallback
                slot.fact_names = []
            else:
                slot.failed = True  # a failed RULES_UPDATE: the previous ruleset stays
            return
        slot.compiled = task.result()
        slot.fact_names = _fact_names(slot.compiled)
        if getattr(slot.compiled, "failed", 0):
            self._schedule_recompile(slot)

    def _schedule_recompile(self, slot: RulesetSlot) -> None:
        try:
            t = asyncio.get_running_loop().create_task(self._recompile(slot))
        except RuntimeError:
            return
        self._retries.add(t)
        t.add_done_callback(self._retries.discard)

    @staticmethod
    def _retry_delays():
        yield from RETRY_DELAYS_S
        total = sum(RETRY_DELAYS_S)
        while total < RETRY_FOR_S:
            total += RETRY_EVERY_S
            yield RETRY_EVERY_S

    async def _recompile(self, slot: RulesetSlot) -> None:
        for delay in self._retry_delays():
            await asyncio.sleep(delay)
            if self.ended_at is not None:
                return
            try:
                rs = await self._compile_fn(slot.raw)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("recompile failed for %s seq %s", self.session_id, slot.seq)
                continue
            cur = slot.compiled
            if cur is None or rs.failed < cur.failed:
                log.info("recompiled %s seq %s: %d -> %d failed rules", self.session_id,
                         slot.seq, cur.failed if cur else -1, rs.failed)
                slot.compiled = rs
                slot.fact_names = _fact_names(rs)
            if slot.compiled.failed == 0:
                return

    def _current_effective(self) -> CompiledRuleset:
        """Best ruleset available right now without waiting: the newest compiled
        one, else the first ruleset's default-only fallback."""
        for slot in reversed(self.rulesets):
            if slot.compiled is not None:
                return slot.compiled
        return self.rulesets[0].fallback

    async def _live_ruleset(self, deadline: float) -> tuple[CompiledRuleset, list[str]]:
        loop = asyncio.get_running_loop()
        for slot in reversed(self.rulesets):
            if slot.failed:
                continue  # fall back to the ruleset before it
            if slot.compiled is None:
                remaining = deadline - loop.time()
                try:
                    if remaining <= 0:
                        raise TimeoutError
                    if not slot.task.done():
                        await asyncio.wait_for(asyncio.shield(slot.task), remaining)
                except asyncio.CancelledError:
                    if not slot.task.cancelled():
                        raise  # we were cancelled ourselves
                except Exception:
                    pass
                if slot.task.done():
                    self._on_compiled(slot, slot.task)
                if slot.failed:
                    continue
                if slot.compiled is None:  # still compiling at our deadline: answer in time
                    log.warning("ruleset for %s seq %s not ready; using fallback",
                                self.session_id, slot.seq)
                    fb = self._current_effective()
                    return fb, _fact_names(fb)
            return slot.compiled, slot.fact_names
        fb = self.rulesets[0].fallback
        return fb, []

    # ------------------------------------------------------------- pipeline
    def has_account(self, account_id: Any) -> bool:
        return isinstance(account_id, str) and account_id in self.accounts

    async def process(self, ev: dict, deadline: float) -> tuple[int, dict]:
        typ = ev["type"]
        t = parse_ts(ev["ts"])
        if typ in MONEY_OUT:
            body = await self._money_out(ev, t, deadline)
        elif typ in MONEY_IN:
            body = self._money_in(ev)
        else:
            if typ == "RULES_UPDATE":
                self._install_ruleset(ev["seq"], ev["rules"], fallback=_default_only(ev["rules"]))
            elif typ == "ANALYST_VERDICT":
                self._verdict(ev)
            elif typ == "SESSION_END":
                self.ended_at = asyncio.get_running_loop().time()
            body = ack_body()
        self.history.append(HistEvent(t, ev))
        self.processed[ev["seq"]] = ev
        self.timeline.append({
            "seq": ev["seq"], "type": typ, "ts": ev["ts"], "account_id": ev.get("account_id"),
            "amount": ev.get("amount"), "decision": body["decision"],
            "reason_codes": body["reason_codes"], "matched_rules": body["matched_rules"],
            "balance_after": body.get("balance_after"),
        })
        return 200, body

    def _money_in(self, ev: dict) -> dict:
        acct = self.accounts[ev["account_id"]]
        acct.available += ev["amount"]
        return {
            "decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": [],
            "balance_after": acct.available, "facts": {},
            "explanation": f"APPROVE: {ev['type']} of {ev['amount']} credited; money coming in is never checked by rules.",
        }

    async def _money_out(self, ev: dict, t: int, deadline: float) -> dict:
        acct = self.accounts[ev["account_id"]]
        amount: int = ev["amount"]
        if acct.frozen:
            return self._system_decline(acct, "ACCOUNT_FROZEN", f"account {acct.account_id} is frozen")
        if acct.available < amount:
            return self._system_decline(
                acct, "INSUFFICIENT_FUNDS", f"available {acct.available} is less than {amount}")

        rs, names = await self._live_ruleset(deadline)
        resolve = make_resolver(ev, t, self.history,
                                FactContext(available_before=acct.available,
                                            confirmed_fraud=self.confirmed_fraud))
        result = run_rules(rs, resolve)
        facts = {name: resolve(name) for name in names}
        decision, reasons = result.decision, list(result.reason_codes)
        notes: list[str] = []

        hour = dhaka_dt(t).strftime("%Y-%m-%dT%H")
        if decision == "HOLD" and self.hold_count.get(hour, 0) >= self.capacity:
            decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            notes.append(f"analyst capacity {self.capacity}/h for {hour}:00 used up, so HOLD became APPROVE")

        actions: list[dict] = []
        if decision == "DECLINE" and result.freeze:
            actions = [{"type": "FREEZE", "account_id": acct.account_id}]
            acct.frozen = True

        internal_to = None
        if ev["type"] == "TRANSFER" and ev.get("rail") == "INTERNAL":
            internal_to = ev["counterparty"]["account_id"]
        if decision == "APPROVE":
            acct.available -= amount
            if internal_to in self.accounts:
                self.accounts[internal_to].available += amount
        elif decision == "HOLD":
            acct.available -= amount
            self.holds[ev["seq"]] = Hold(ev["seq"], acct.account_id, amount, internal_to)
            self.hold_count[hour] = self.hold_count.get(hour, 0) + 1

        if result.matched_rules:
            why = f"{decision} by {', '.join(result.matched_rules)} ({', '.join(result.reason_codes)})"
        else:
            why = f"{decision}: no rule matched, ruleset {rs.version} default"
        if facts:
            why += "; facts: " + ", ".join(f"{k}={_fmt(v)}" for k, v in facts.items())
        if notes:
            why += "; " + "; ".join(notes)
        if actions:
            why += f"; account {acct.account_id} frozen"
        return {
            "decision": decision, "reason_codes": reasons, "matched_rules": list(result.matched_rules),
            "actions": actions, "balance_after": acct.available, "facts": facts, "explanation": why + ".",
        }

    def _system_decline(self, acct: Account, code: str, why: str) -> dict:
        return {
            "decision": "DECLINE", "reason_codes": [code], "matched_rules": [], "actions": [],
            "balance_after": acct.available, "facts": {}, "explanation": f"DECLINE: {why}.",
        }

    def _verdict(self, ev: dict) -> None:
        ref = ev["ref_seq"]
        hold = self.holds.get(ref)
        if hold is not None and hold.open and ref < ev["seq"]:
            hold.open = False
            if ev["verdict"] == "FRAUD":
                self.accounts[hold.account_id].available += hold.amount  # released
            elif hold.internal_to in self.accounts:
                self.accounts[hold.internal_to].available += hold.amount  # captured: credit receiver
        if ev["verdict"] == "FRAUD":
            ref_ev = self.processed.get(ref)
            if ref_ev is not None and ref_ev["type"] == "TRANSFER":
                self.confirmed_fraud.add(ref_ev["counterparty"]["account_id"])

    # -------------------------------------------------------------- console
    def snapshot(self) -> dict:
        return {
            "session_id": self.session_id,
            "night": [self.night_start, self.night_end],
            "accounts": [
                {"account_id": a.account_id, "customer_id": a.customer_id,
                 "available": a.available, "frozen": a.frozen}
                for a in self.accounts.values()
            ],
            "open_holds": [h.__dict__ for h in self.holds.values() if h.open],
            "confirmed_fraud": sorted(self.confirmed_fraud),
            "rulesets": [
                {"seq": s.seq, "version": s.raw.get("version"), "ready": s.compiled is not None,
                 "rules": [
                     {"id": r.get("id"), "priority": r.get("priority"), "enabled": r.get("enabled"),
                      "text": r.get("text"),
                      "compiled": next((c.__dict__ for c in (s.compiled.rules if s.compiled else ())
                                        if c.id == r.get("id")), None)}
                     for r in s.raw.get("rules", [])
                 ]}
                for s in self.rulesets
            ],
            "timeline": self.timeline,
        }
