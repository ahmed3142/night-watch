import asyncio
import copy

from app.engine import Session
from tests.helpers import (
    ALWAYS, N0_EVENTS, N0_EXPECTED, NIGHT0_TABLE, credit, graded_diff, rule, start,
    stub_compiler, transfer, ts, verdict,
)


def far() -> float:
    return asyncio.get_running_loop().time() + 5


async def run(s: Session, ev: dict) -> dict:
    status, body = await s.process(ev, far())
    assert status == 200
    return body


async def test_night0_in_order():
    s = Session(N0_EVENTS[0], compile_fn=stub_compiler(NIGHT0_TABLE))
    for ev in sorted(N0_EVENTS, key=lambda e: e["seq"]):
        body = await run(s, ev)
        status, exp = N0_EXPECTED[ev["seq"]]
        assert graded_diff(body, exp) == [], ev["seq"]


async def test_money_in_credits_frozen_account_and_freeze_action():
    table = {"D": (ALWAYS, "DECLINE", "ACCOUNT_TAKEOVER", True, True)}
    s = Session(start([rule("D")]), compile_fn=stub_compiler(table))
    await run(s, start([rule("D")]))
    b = await run(s, transfer(2, ts(23, 0), 1000))
    assert b["decision"] == "DECLINE" and b["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    assert b["balance_after"] == 80000
    b = await run(s, credit(3, ts(23, 1), 500))
    assert (b["decision"], b["reason_codes"], b["balance_after"]) == ("APPROVE", ["NONE"], 80500)
    b = await run(s, transfer(4, ts(23, 2), 10))
    assert (b["decision"], b["reason_codes"], b["matched_rules"], b["actions"], b["facts"]) == \
        ("DECLINE", ["ACCOUNT_FROZEN"], [], [], {})


async def test_insufficient_funds_precedes_rules():
    table = {"H": ({"fact": "f.out_count_10m", "op": "gte", "value": 0}, "HOLD", "MULE_ACTIVITY", False, False)}
    s = Session(start([rule("H")]), compile_fn=stub_compiler(table))
    await run(s, start([rule("H")]))
    b = await run(s, transfer(2, ts(23, 0), 80001))
    assert (b["decision"], b["reason_codes"], b["matched_rules"], b["facts"], b["balance_after"]) == \
        ("DECLINE", ["INSUFFICIENT_FUNDS"], [], {}, 80000)
    b = await run(s, transfer(3, ts(23, 1), 80000))
    assert (b["decision"], b["facts"], b["balance_after"]) == ("HOLD", {"f.out_count_10m": 1}, 0)


async def test_hold_capacity_per_clock_hour():
    table = {"H": (ALWAYS, "HOLD", "MULE_ACTIVITY", False, False)}
    s = Session(start([rule("H")], capacity=1), compile_fn=stub_compiler(table))
    await run(s, start([rule("H")], capacity=1))
    b = await run(s, transfer(2, ts(23, 0), 100))
    assert (b["decision"], b["reason_codes"]) == ("HOLD", ["MULE_ACTIVITY"])
    b = await run(s, transfer(3, ts(23, 59, ss=59), 100))
    assert (b["decision"], b["reason_codes"], b["matched_rules"]) == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["H"])
    assert b["balance_after"] == 80000 - 200
    b = await run(s, transfer(4, ts(0, 5, day=11), 100))
    assert b["decision"] == "HOLD"


async def test_verdicts_release_capture_and_confirmed_fraud():
    table = {"H": (ALWAYS, "HOLD", "MULE_ACTIVITY", False, False)}
    s = Session(start([rule("H")]), compile_fn=stub_compiler(table))
    await run(s, start([rule("H")]))
    b = await run(s, transfer(2, ts(23, 0), 15000, cp="X-9"))
    assert b["balance_after"] == 65000
    await run(s, verdict(3, ts(23, 5), 2, "FRAUD"))
    assert s.accounts["A-1"].available == 80000
    assert "X-9" in s.confirmed_fraud
    await run(s, verdict(4, ts(23, 6), 2, "LEGIT"))  # already resolved: no effect
    assert s.accounts["A-1"].available == 80000
    b = await run(s, transfer(5, ts(23, 10), 700, cp="A-2", rail="INTERNAL"))
    assert b["balance_after"] == 79300 and s.accounts["A-2"].available == 1000
    await run(s, verdict(6, ts(23, 11), 5, "LEGIT"))
    assert s.accounts["A-1"].available == 79300 and s.accounts["A-2"].available == 1700


async def test_fraud_verdict_on_declined_transfer_still_marks_payee():
    s = Session(start([]), compile_fn=stub_compiler({}))
    await run(s, start([]))
    b = await run(s, transfer(2, ts(23, 0), 90000, cp="X-5"))
    assert b["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    await run(s, verdict(3, ts(23, 1), 2, "FRAUD"))
    assert "X-5" in s.confirmed_fraud


async def test_verdict_on_unknown_seq_no_effect():
    s = Session(start([]), compile_fn=stub_compiler({}))
    await run(s, start([]))
    b = await run(s, verdict(2, ts(23, 0), 99, "FRAUD"))
    assert b == {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
    assert s.accounts["A-1"].available == 80000


async def test_internal_approve_credits_receiver():
    s = Session(start([]), compile_fn=stub_compiler({}))
    await run(s, start([]))
    b = await run(s, transfer(2, ts(23, 0), 5000, cp="A-2", rail="INTERNAL"))
    assert (b["decision"], b["balance_after"]) == ("APPROVE", 75000)
    assert s.accounts["A-2"].available == 6000


async def test_rules_update_swaps_and_features_see_old_history():
    upd = {"session_id": "S-T", "seq": 3, "type": "RULES_UPDATE", "ts": ts(23, 1), "received_at": ts(23, 1),
           "rules": {"version": "T-2", "default": {"decision": "APPROVE", "reason": "NONE"},
                     "rules": [rule("N")]}}
    table = {"N": ({"fact": "f.out_count_10m", "op": "gte", "value": 1}, "HOLD", "MULE_ACTIVITY", False, False)}
    s = Session(start([]), compile_fn=stub_compiler(table))
    await run(s, start([]))
    assert (await run(s, transfer(2, ts(23, 0), 100)))["decision"] == "APPROVE"
    await run(s, upd)
    b = await run(s, transfer(4, ts(23, 2), 100))
    assert (b["decision"], b["matched_rules"], b["facts"]) == ("HOLD", ["N"], {"f.out_count_10m": 1})


async def test_slow_compile_falls_back_before_deadline():
    async def slow(raw):
        await asyncio.sleep(10)

    s = Session(start([rule("X")], default=("APPROVE", "NONE")), compile_fn=slow)
    loop = asyncio.get_running_loop()
    await s.process(start([rule("X")]), loop.time() + 1)
    t0 = loop.time()
    status, b = await s.process(transfer(2, ts(23, 0), 100), t0 + 0.3)
    assert loop.time() - t0 < 1.0
    assert (status, b["decision"], b["reason_codes"]) == (200, "APPROVE", ["NONE"])
    for slot in s.rulesets:
        slot.task.cancel()


async def test_compile_error_keeps_previous_ruleset():
    calls = []
    good = stub_compiler({"H": (ALWAYS, "HOLD", "CARD_TESTING", False, False)}, calls)

    async def flaky(raw):
        if raw["version"] == "BAD":
            raise RuntimeError("llm down")
        return await good(raw)

    s = Session(start([rule("H")]), compile_fn=flaky)
    await run(s, start([rule("H")]))
    bad = {"session_id": "S-T", "seq": 2, "type": "RULES_UPDATE", "ts": ts(23, 0), "received_at": ts(23, 0),
           "rules": {"version": "BAD", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}}
    await run(s, bad)
    b = await run(s, transfer(3, ts(23, 1), 100))
    assert (b["decision"], b["matched_rules"]) == ("HOLD", ["H"])


async def test_start_survives_compile_fn_that_raises_immediately():
    def broken(raw):  # not even a coroutine: raises when called
        raise RuntimeError("no OpenAI key")

    s = Session(start([rule("H")]), compile_fn=broken)
    assert (await run(s, start([rule("H")])))["decision"] == "ACK"
    b = await run(s, transfer(2, ts(23, 1), 100))
    assert (b["decision"], b["matched_rules"]) == ("APPROVE", [])


async def test_start_survives_missing_compiler(monkeypatch):
    import builtins
    real_import = builtins.__import__

    def no_compiler(name, *a, **kw):
        if name == "app.compiler":
            raise ImportError("compiler missing")
        return real_import(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", no_compiler)
    s = Session(start([rule("H")]))
    assert (await run(s, start([rule("H")])))["decision"] == "ACK"
    b = await run(s, transfer(2, ts(23, 1), 100))
    assert b["decision"] == "APPROVE"


async def test_malformed_default_still_acks():
    st = start([rule("H")])
    st["config"]["rules"]["default"] = "APPROVE"
    s = Session(st, compile_fn=stub_compiler({"H": (ALWAYS, "HOLD", "CARD_TESTING", False, False)}))
    assert (await run(s, st))["decision"] == "ACK"


async def test_year_one_timestamp_computes_hour():
    table = {"H": ({"fact": "txn.hour", "op": "eq", "value": 3}, "HOLD", "CARD_TESTING", False, False)}
    st = start([rule("H")])
    s = Session(st, compile_fn=stub_compiler(table))
    await run(s, st)
    ev = transfer(2, ts(23, 1), 100)
    ev["ts"] = ev["received_at"] = "0001-01-01T03:00:00+06:00"
    b = await run(s, ev)
    assert (b["decision"], b["facts"]) == ("HOLD", {"txn.hour": 3})
