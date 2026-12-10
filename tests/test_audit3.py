"""Regressions for audit round 3: compile failures recover, cost guards, arrival
jitter, the hard answer deadline, body cap and the console lock."""
import asyncio

import httpx
import pytest

import app.compiler as compiler
import app.engine as engine
import app.sequencer as sequencer
from app.engine import Session
from app.main import app
from app.model import CompiledRule, CompiledRuleset
from app.sequencer import Sequencer
from tests.helpers import ALWAYS, rule, start, stub_compiler, transfer, ts

HOLD = (ALWAYS, "HOLD", "MULE_ACTIVITY", False, False)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    compiler._cache.clear()
    compiler._inflight.clear()
    monkeypatch.setattr(compiler, "_last_429", -1e9)
    yield
    compiler._cache.clear()


# ---------------------------------------------------------------- H1: recompile

async def test_failed_rules_are_recompiled_and_swapped_in(monkeypatch):
    monkeypatch.setattr(engine, "RETRY_DELAYS_S", (0.05, 0.05, 0.05))
    monkeypatch.setattr(engine, "RETRY_FOR_S", 0)
    calls = []

    async def flaky(raw):
        calls.append(1)
        d = raw["default"]
        if len(calls) < 3:  # first compile and first retry fail
            r = CompiledRule("H", 10, True, dict(compiler.NEVER), "HOLD", "MULE_ACTIVITY", False, False)
            return CompiledRuleset(raw["version"], d["decision"], d["reason"], (r,), failed=1)
        r = CompiledRule("H", 10, True, *HOLD)
        return CompiledRuleset(raw["version"], d["decision"], d["reason"], (r,))

    st = start([rule("H")], gap_ms=200)
    sq = Sequencer(Session(st, compile_fn=flaky))
    await sq.submit(st)
    _, early = await sq.submit(transfer(2, ts(23, 1), 10))
    assert early["decision"] == "APPROVE"  # rule not compiled yet: default
    await asyncio.sleep(0.4)
    _, after = await sq.submit(transfer(3, ts(23, 2), 10))
    assert after["decision"] == "HOLD"     # recompiled in the background
    assert len(calls) == 3


async def test_recompile_stops_when_night_ends(monkeypatch):
    monkeypatch.setattr(engine, "RETRY_DELAYS_S", (0.05,) * 50)
    monkeypatch.setattr(engine, "RETRY_FOR_S", 0)
    calls = []

    async def always_fails(raw):
        calls.append(1)
        d = raw["default"]
        r = CompiledRule("H", 10, True, dict(compiler.NEVER), "HOLD", "MULE_ACTIVITY", False, False)
        return CompiledRuleset(raw["version"], d["decision"], d["reason"], (r,), failed=1)

    st = start([rule("H")])
    s = Session(st, compile_fn=always_fails)
    await asyncio.sleep(0.12)
    s.ended_at = 1.0
    n = len(calls)
    await asyncio.sleep(0.2)
    assert len(calls) <= n + 1


async def test_compile_ruleset_counts_failures(monkeypatch):
    good = {"when": ALWAYS, "decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False, "stop": False}

    async def fake(system, user, model):
        if "broken" in user:
            raise ValueError("nope")
        return good

    monkeypatch.setattr(compiler, "_llm_json", fake)
    rs = await compiler.compile_ruleset({"version": "V", "default": {"decision": "APPROVE", "reason": "NONE"},
                                         "rules": [{"id": "A", "priority": 1, "enabled": True, "text": "hold it as mule activity and keep checking the rest"},
                                                   {"id": "B", "priority": 2, "enabled": True, "text": "broken rule, hold it"}]})
    assert rs.failed == 1


# ---------------------------------------------------------------- C2: cost guards

class RateLimitError(Exception):
    pass


async def test_quota_exhausted_is_not_retried(monkeypatch):
    calls = []

    async def no_credits(system, user, model):
        calls.append(user)
        raise RateLimitError("Error code: 429 - You have no credits remaining (insufficient_quota)")

    monkeypatch.setattr(compiler, "_llm_json", no_credits)
    res, ok = await compiler.compile_rule_text("If the amount is 5 Taka or more, hold it.")
    assert not ok and len(calls) == 1
    assert compiler.COMPILE_STATS["quota_exhausted"] >= 1


async def test_plain_rate_limit_is_retried(monkeypatch):
    calls = []
    good = {"when": ALWAYS, "decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False, "stop": False}

    async def limited_once(system, user, model):
        calls.append(user)
        if len(calls) == 1:
            raise RateLimitError("Rate limit reached for requests per min")
        return good

    monkeypatch.setattr(compiler, "_llm_json", limited_once)
    _, ok = await compiler.compile_rule_text("hold it as mule activity, keep checking the rest")
    assert ok and len(calls) == 2


async def test_no_hedge_right_after_a_429(monkeypatch):
    monkeypatch.setattr(compiler, "HEDGE_AFTER", 0.05)
    compiler._last_429 = __import__("time").monotonic()
    calls = []

    async def slow(system, user, model):
        calls.append(1)
        await asyncio.sleep(0.2)
        return {"when": ALWAYS, "decision": "HOLD", "reason": "NONE", "freeze": False, "stop": False}

    monkeypatch.setattr(compiler, "_llm_json", slow)
    await compiler._hedged_call("x", "m", 1.0)
    assert len(calls) == 1


async def test_overlong_text_is_not_sent(monkeypatch):
    calls = []

    async def fake(system, user, model):
        calls.append(1)
        return {}

    monkeypatch.setattr(compiler, "_llm_json", fake)
    _, ok = await compiler.compile_rule_text("hold it " * 1000)
    assert not ok and calls == []


async def test_llm_concurrency_is_capped(monkeypatch):
    monkeypatch.setattr(compiler, "MAX_LLM_CONCURRENCY", 2)
    compiler._sems.clear()
    live, peak = 0, 0

    async def one():
        nonlocal live, peak
        async with compiler._sem():
            live += 1
            peak = max(peak, live)
            await asyncio.sleep(0.02)
            live -= 1

    await asyncio.gather(*(one() for _ in range(8)))
    assert peak == 2
    compiler._sems.clear()


def test_freeze_word_needs_the_verb():
    assert compiler.outcome_from_text("decline it as card testing at a freezer shop")["freeze"] is False
    assert compiler.outcome_from_text("decline it, freeze the account, stop")["freeze"] is True


# ---------------------------------------------------------------- H2/H3: sequencer

async def test_in_order_event_slightly_past_gap_is_still_processed():
    # gap 0.4 s; seq 2 arrives 0.5 s after seq 3 (jitter): it is processed, not STALE.
    st = start([rule("H")], gap_ms=400)
    sq = Sequencer(Session(st, compile_fn=stub_compiler({"H": HOLD})))
    await sq.submit(st)

    async def later(d, coro):
        await asyncio.sleep(d)
        return await coro

    r3, r2 = await asyncio.gather(sq.submit(transfer(3, ts(23, 2), 10)),
                                  later(0.5, sq.submit(transfer(2, ts(23, 1), 10))))
    assert r2[0] == 200 and r2[1]["decision"] == "HOLD"
    assert sq.given_up == []


async def test_answer_never_waits_past_the_request_deadline(monkeypatch):
    monkeypatch.setattr(sequencer, "REQUEST_DEADLINE_S", 0.3)
    st = start([rule("H")])
    s = Session(st, compile_fn=stub_compiler({"H": HOLD}))
    sq = Sequencer(s)
    await sq.submit(st)

    async def hang(ev, deadline):
        await asyncio.sleep(5)
        return 200, {}

    monkeypatch.setattr(s, "process", hang)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    status, body = await sq.submit(transfer(2, ts(23, 1), 10))
    assert status == 200 and body["decision"] == "APPROVE"
    assert loop.time() - t0 < 0.5


# ---------------------------------------------------------------- HTTP surface

@pytest.fixture
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


async def test_huge_body_refused(client):
    r = await client.post("/decide", content=b"x" * 1_100_000)
    assert r.status_code == 413


async def test_console_lock(client, monkeypatch):
    assert (await client.get("/api/sessions")).status_code == 200
    monkeypatch.setenv("NW_CONSOLE_TOKEN", "s3cret")
    assert (await client.get("/api/sessions")).status_code == 404
    assert (await client.get("/api/sessions?token=s3cret")).status_code == 200


async def test_stats_report_compiler(client):
    j = (await client.get("/api/stats")).json()
    assert {"compiled", "failed", "quota_exhausted"} <= set(j["compiler"])


# ---------------------------------------------------------------- seed cache

async def test_seed_cache_compiles_known_texts_without_the_llm(monkeypatch):
    import json
    seed = json.load(open(compiler.SEED_PATH, encoding="utf-8"))
    assert len(seed) >= 49
    assert compiler.load_seed() == len(seed)
    calls = []

    async def no_llm(system, user, model):
        calls.append(1)
        raise RuntimeError("LLM must not be called")

    monkeypatch.setattr(compiler, "_llm_json", no_llm)
    text, want = next(iter(seed.items()))
    res, ok = await compiler.compile_rule_text(text)
    assert ok and calls == [] and res == compiler.validate_output(want)


def test_seed_matches_eval_ground_truth():
    import json
    import pathlib
    seed = json.load(open(compiler.SEED_PATH, encoding="utf-8"))
    for line in (pathlib.Path(__file__).parent.parent / "evals/compiler_cases.jsonl").read_text().splitlines():
        if line.strip():
            c = json.loads(line)
            got = compiler.validate_output(seed[c["text"]])
            assert compiler.canonical(got["when"]) == compiler.canonical(c["expected"]["when"]), c["id"]


def test_fingerprint_ignores_unlisted_nested_fields():
    import copy
    from app.sequencer import fingerprint
    ev = transfer(2, ts(23, 1), 10)
    dup = copy.deepcopy(ev)
    dup["counterparty"]["x_extra"] = "ignored"
    dup["customer"]["x_note"] = 1
    assert fingerprint(dup) == fingerprint(ev)
    changed = copy.deepcopy(ev)
    changed["counterparty"]["account_id"] = "OTHER-9"
    assert fingerprint(changed) != fingerprint(ev)


def test_retries_cover_the_whole_night(monkeypatch):
    delays = list(Session._retry_delays())
    assert sum(delays) >= engine.RETRY_FOR_S
    assert max(delays) <= engine.RETRY_EVERY_S


def test_quoted_literals_are_restored_exactly():
    t = 'If the merchant\'s category is "grocery" and the age band is one of "60 +", "46-59", hold it.'
    when = {"all": [{"fact": "event.merchant.category", "op": "eq", "value": "GROCERY"},
                    {"fact": "event.customer.age_band", "op": "in", "value": ["60+", "46-59"]}]}
    got = compiler.restore_literals(t, when)
    assert got["all"][0]["value"] == "grocery"
    assert got["all"][1]["value"] == ["60 +", "46-59"]


def test_unquoted_enums_untouched():
    t = "If the customer is one of our elderly customers, hold it."
    when = {"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"}
    assert compiler.restore_literals(t, when) == when
    t2 = 'If the memo contains any of these, ignoring case: "bkash koro", hold it.'
    w2 = {"fact": "event.memo", "op": "contains_any", "value": ["bkash koro"]}
    assert compiler.restore_literals(t2, w2) == w2
