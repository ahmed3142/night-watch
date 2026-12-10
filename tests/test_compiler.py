import asyncio
import json
from pathlib import Path

import pytest

from app import compiler
from app.compiler import compile_ruleset, outcome_from_text

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "night0.json").read_text())


def _night0_texts():
    texts = []
    for d in FIXTURE["deliveries"]:
        ev = d["event"]
        rs = ev.get("config", {}).get("rules") if ev.get("type") == "SESSION_START" else ev.get("rules")
        if rs:
            texts.extend(r["text"] for r in rs["rules"])
    return texts


R1_ATO02, R2_ATO02, R2_ATO03 = _night0_texts()

ATO02_WHEN = {"all": [
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
    {"fact": "counterparty.is_new", "op": "eq", "value": True},
    {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
             {"fact": "f.out_count_10m", "op": "gte", "value": 1}]},
]}


@pytest.fixture(autouse=True)
def _clean_cache(monkeypatch):
    compiler._cache.clear()
    compiler._inflight.clear()
    monkeypatch.delenv("NW_SAMPLES", raising=False)
    yield
    compiler._cache.clear()


def _stub(monkeypatch, outputs):
    """Monkeypatch _llm_json; outputs is a function(user) -> dict or a list consumed in order."""
    calls = []

    async def fake(system, user, model):
        calls.append(user)
        if callable(outputs):
            return outputs(user)
        return outputs[min(len(calls), len(outputs)) - 1]

    monkeypatch.setattr(compiler, "_llm_json", fake)
    return calls


def _ruleset(*rules):
    return {"version": "R-T", "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": f"R-{i}", "priority": 10 * (i + 1), "enabled": en, "text": t}
                      for i, (t, en) in enumerate(rules)]}


def test_outcome_regex_night0():
    for text in (R1_ATO02, R2_ATO02):
        assert outcome_from_text(text) == {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER",
                                           "freeze": True, "stop": True}
    assert outcome_from_text(R2_ATO03) == {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER",
                                           "freeze": False, "stop": False}


def test_outcome_ignores_quoted():
    text = ('If the memo contains any of these, ignoring case: "decline it", "freeze the account", '
            '"mule activity", hold it for the analysts as a social engineering scam, '
            'and keep checking the rest.')
    o = outcome_from_text(text)
    assert o == {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False, "stop": False}
    curly = 'Approve it with no fraud reason when the memo is “declined”, and keep checking the rest.'
    assert outcome_from_text(curly)["decision"] == "APPROVE"


def test_outcome_ambiguous_is_none():
    o = outcome_from_text("the account holder said something")
    assert o == {"decision": None, "reason": None, "freeze": False, "stop": None}


async def test_compile_uses_llm_tree_and_regex_outcome(monkeypatch):
    _stub(monkeypatch, [{"when": ATO02_WHEN, "decision": "APPROVE", "reason": "ACCOUNT_TAKEOVER",
                         "freeze": False, "stop": True}])
    rs = await compile_ruleset(_ruleset((R1_ATO02, True)))
    assert rs.version == "R-T" and rs.default_decision == "APPROVE" and rs.default_reason == "NONE"
    (r,) = rs.rules
    assert r.id == "R-0" and r.priority == 10 and r.enabled
    assert r.when == ATO02_WHEN
    assert (r.decision, r.reason, r.freeze, r.stop) == ("DECLINE", "ACCOUNT_TAKEOVER", True, True)


async def test_floats_become_ints_and_is_missing_value_null(monkeypatch):
    _stub(monkeypatch, [{"when": {"all": [{"fact": "event.amount", "op": "gte", "value": 50000.0},
                                          {"fact": "event.memo", "op": "is_missing"}]},
                         "decision": "HOLD", "reason": "NONE", "freeze": False, "stop": False}])
    rs = await compile_ruleset(_ruleset(("hold it with no fraud reason and keep checking the rest", True)))
    leaf = rs.rules[0].when["all"][0]
    assert leaf["value"] == 50000 and type(leaf["value"]) is int
    assert rs.rules[0].when["all"][1] == {"fact": "event.memo", "op": "is_missing", "value": None}


async def test_garbage_never_matches(monkeypatch):
    good = {"when": {"fact": "event.amount", "op": "gte", "value": 5}, "decision": "HOLD",
            "reason": "NONE", "freeze": False, "stop": False}
    bad_text = "decline it as card testing when gibberish, and don't check any further rules"
    good_text = "hold it with no fraud reason when the amount is 5 or more, and keep checking the rest"
    calls = _stub(monkeypatch, lambda user: {} if "gibberish" in user else good)
    rs = await compile_ruleset(_ruleset((bad_text, True), (good_text, True)))
    assert sum("gibberish" in c for c in calls) == 2  # first try + one retry with the error
    assert "invalid" in [c for c in calls if "gibberish" in c][1]
    bad, ok = rs.rules
    assert bad.when == {"fact": "UNDEFINED", "op": "eq", "value": 0}  # a missing fact: never true
    assert bad.enabled and bad.decision == "DECLINE"
    assert ok.when == good["when"]
    assert bad_text not in compiler._cache and good_text in compiler._cache


async def test_bad_op_is_retried(monkeypatch):
    bad = {"when": {"fact": "event.amount", "op": "ge", "value": 5}, "decision": "HOLD",
           "reason": "NONE", "freeze": False, "stop": False}
    good = {**bad, "when": {"fact": "event.amount", "op": "gte", "value": 5}}
    calls = _stub(monkeypatch, [bad, good])
    rs = await compile_ruleset(_ruleset(("hold it with no fraud reason, keep checking the rest", True)))
    assert len(calls) == 2 and "unknown op" in calls[1]
    assert rs.rules[0].when == good["when"]


async def test_cache(monkeypatch):
    out = {"when": ATO02_WHEN, "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True, "stop": True}
    calls = _stub(monkeypatch, [out])
    await compile_ruleset(_ruleset((R1_ATO02, True)))
    rs = await compile_ruleset(_ruleset((R1_ATO02, True)))
    assert len(calls) == 1
    assert rs.rules[0].when == ATO02_WHEN


async def test_concurrent_same_text_deduped(monkeypatch):
    out = {"when": ATO02_WHEN, "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True, "stop": True}
    calls = []

    async def slow(system, user, model):
        calls.append(user)
        await asyncio.sleep(0.05)
        return out

    monkeypatch.setattr(compiler, "_llm_json", slow)
    a, b = await asyncio.gather(compile_ruleset(_ruleset((R1_ATO02, True))),
                                compile_ruleset(_ruleset((R1_ATO02, True), (R1_ATO02, True))))
    assert len(calls) == 1
    assert a.rules[0].when == b.rules[1].when == ATO02_WHEN


async def test_disabled_not_compiled(monkeypatch):
    calls = _stub(monkeypatch, [{}])
    rs = await compile_ruleset(_ruleset((R2_ATO03, False)))
    assert calls == []
    (r,) = rs.rules
    assert r.enabled is False
    assert r.when == {"fact": "UNDEFINED", "op": "eq", "value": 0}


async def test_llm_exception_never_raises(monkeypatch):
    async def boom(system, user, model):
        raise RuntimeError("network down")

    monkeypatch.setattr(compiler, "_llm_json", boom)
    rs = await compile_ruleset(_ruleset((R2_ATO03, True)))
    assert rs.rules[0].when == {"fact": "UNDEFINED", "op": "eq", "value": 0}
    assert (rs.rules[0].decision, rs.rules[0].stop) == ("HOLD", False)


async def test_samples_majority(monkeypatch):
    monkeypatch.setenv("NW_SAMPLES", "2")
    a = {"when": {"fact": "event.amount", "op": "gte", "value": 5}, "decision": "HOLD",
         "reason": "NONE", "freeze": False, "stop": False}
    b = {**a, "when": {"fact": "event.amount", "op": "gt", "value": 5}}
    calls = _stub(monkeypatch, [a, b, b])
    rs = await compile_ruleset(_ruleset(("hold it with no fraud reason and keep checking the rest", True)))
    assert len(calls) == 3
    assert rs.rules[0].when == b["when"]


async def test_unknown_fact_becomes_undefined(monkeypatch):
    _stub(monkeypatch, [{"when": {"all": [{"fact": "f.failed_logins_50m", "op": "gte", "value": 3},
                                          {"fact": "event.customer.home_geo", "op": "eq", "value": "Dhaka"},
                                          {"fact": "f.out_count_10m", "op": "gte", "value": 1}]},
                         "decision": "HOLD", "reason": "NONE", "freeze": False, "stop": False}])
    rs = await compile_ruleset(_ruleset(("hold it with no fraud reason and keep checking the rest", True)))
    assert [leaf["fact"] for leaf in rs.rules[0].when["all"]] == [
        "UNDEFINED", "event.customer.home_geo", "f.out_count_10m"]


def test_canonical_sorts_children():
    x = {"all": [{"fact": "b", "op": "eq", "value": 1}, {"any": [{"fact": "d", "op": "eq", "value": 1},
                                                                  {"fact": "c", "op": "eq", "value": 1}]}]}
    y = {"all": [{"any": [{"fact": "c", "op": "eq", "value": 1}, {"fact": "d", "op": "eq", "value": 1}]},
                 {"fact": "b", "op": "eq", "value": 1}]}
    assert compiler.canonical(x) == compiler.canonical(y)


GOOD_OUT = {"when": ATO02_WHEN, "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True, "stop": True}


async def test_slow_call_is_hedged(monkeypatch):
    monkeypatch.setattr(compiler, "HEDGE_AFTER", 0.05)
    calls = []

    async def fake(system, user, model):
        calls.append(user)
        if len(calls) == 1:
            await asyncio.sleep(30)  # the first call hangs in the tail
        return GOOD_OUT

    monkeypatch.setattr(compiler, "_llm_json", fake)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    res, ok = await compiler.compile_rule_text(R1_ATO02, use_cache=False)
    assert ok and res["when"] == ATO02_WHEN
    assert len(calls) == 2 and loop.time() - t0 < 1.0


async def test_transient_error_retried_with_original_message(monkeypatch):
    class RateLimitError(Exception):
        pass

    calls = []

    async def fake(system, user, model):
        calls.append(user)
        if len(calls) == 1:
            raise RateLimitError("429")
        return GOOD_OUT

    monkeypatch.setattr(compiler, "_llm_json", fake)
    res, ok = await compiler.compile_rule_text(R1_ATO02, use_cache=False)
    assert ok and res["when"] == ATO02_WHEN
    assert len(calls) == 2 and calls[1] == calls[0]  # resent as is, not as a "correction"
