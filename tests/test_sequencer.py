import asyncio
import copy

import httpx
import pytest

import app.engine as engine
import app.main as main
from app.engine import Session
from app.sequencer import Sequencer
from tests.helpers import (
    ALWAYS, N0_EVENTS, N0_EXPECTED, NIGHT0_TABLE, graded_diff, rule, sim_swap, start,
    stub_compiler, transfer, ts,
)

HOLD_TABLE = {"H": (ALWAYS, "HOLD", "MULE_ACTIVITY", False, False)}


async def new_seq(rules=None, table=None, gap_ms=200) -> Sequencer:
    st = start(rules or [], gap_ms=gap_ms)
    sq = Sequencer(Session(st, compile_fn=stub_compiler(table or {})))
    assert (await sq.submit(st))[0] == 200
    return sq


async def later(delay: float, coro):
    await asyncio.sleep(delay)
    return await coro


async def test_ooo_reorders():
    sq = await new_seq()
    r3, r2 = await asyncio.gather(sq.submit(sim_swap(3, ts(23, 2))),
                                  later(0.05, sq.submit(transfer(2, ts(23, 1), 10))))
    assert r2[0] == r3[0] == 200
    assert [h.ev["seq"] for h in sq.session.history] == [1, 2, 3]


async def test_duplicate_done_replays_even_after_rules_change():
    sq = await new_seq([rule("H")], HOLD_TABLE)
    ev = transfer(2, ts(23, 1), 10)
    first = await sq.submit(ev)
    dup = copy.deepcopy(ev)
    dup["received_at"] = ts(23, 9)
    assert await sq.submit(dup) == first
    assert sq.session.accounts["A-1"].available == 80000 - 10


async def test_duplicate_while_pending_shares_answer():
    sq = await new_seq([rule("H")], HOLD_TABLE, gap_ms=1000)
    ev3 = transfer(3, ts(23, 2), 10)
    a, b, _ = await asyncio.gather(sq.submit(ev3), later(0.02, sq.submit(copy.deepcopy(ev3))),
                                   later(0.05, sq.submit(transfer(2, ts(23, 1), 10))))
    assert a == b and a[1]["decision"] == "HOLD"
    assert sq.session.accounts["A-1"].available == 80000 - 20


async def test_payload_mismatch_done_and_pending():
    sq = await new_seq(gap_ms=1000)
    await sq.submit(transfer(2, ts(23, 1), 10))
    assert await sq.submit(transfer(2, ts(23, 1), 11)) == (409, {"error": "PAYLOAD_MISMATCH"})
    t4 = asyncio.ensure_future(sq.submit(transfer(4, ts(23, 3), 10)))
    await asyncio.sleep(0.02)
    assert await sq.submit(transfer(4, ts(23, 3), 99)) == (409, {"error": "PAYLOAD_MISMATCH"})
    await sq.submit(sim_swap(3, ts(23, 2)))
    assert (await t4)[0] == 200


async def test_gap_timeout_then_stale():
    sq = await new_seq(gap_ms=200)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    status, _ = await sq.submit(transfer(3, ts(23, 2), 10))
    waited = loop.time() - t0
    assert status == 200 and 0.18 <= waited < 1.0
    assert await sq.submit(transfer(2, ts(23, 1), 10)) == (409, {"error": "STALE_SEQ"})
    assert [h.ev["seq"] for h in sq.session.history] == [1, 3]


async def test_several_lost_seqs_give_up_together():
    sq = await new_seq(gap_ms=200)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    status, _ = await sq.submit(transfer(7, ts(23, 6), 10))  # 2..6 never arrive
    waited = loop.time() - t0
    assert status == 200 and 0.18 <= waited < 0.4
    assert sq.given_up == [(2, 6)]


async def test_gap_counts_from_first_waiting_arrival():
    sq = await new_seq(gap_ms=300)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    r4, r3 = await asyncio.gather(sq.submit(transfer(4, ts(23, 3), 10)),
                                  later(0.2, sq.submit(transfer(3, ts(23, 2), 10))))
    assert r3[0] == r4[0] == 200
    assert loop.time() - t0 < 0.55  # gap 0.3 + jitter slack 0.15; not 0.2 + 0.3 per missing seq
    assert sq.given_up == [(2, 2)]


async def test_compile_wait_ends_by_earliest_queued_deadline(monkeypatch):
    import app.sequencer as sequencer
    monkeypatch.setattr(sequencer, "DEADLINE_S", 0.6)

    async def never(raw):
        await asyncio.sleep(60)

    st = start([rule("H")], gap_ms=1000)
    sq = Sequencer(Session(st, compile_fn=never))
    assert (await sq.submit(st))[0] == 200
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    times = {}

    async def timed(ev):
        r = await sq.submit(ev)
        times[ev["seq"]] = loop.time() - t0
        return r

    r3, r2 = await asyncio.gather(timed(transfer(3, ts(23, 2), 10)),
                                  later(0.3, timed(transfer(2, ts(23, 1), 10))))
    assert r2[0] == r3[0] == 200
    assert times[3] < 0.75  # seq 3 arrived first; its 0.6 s budget bounds the wait


async def test_huge_seq_gives_up_in_one_step():
    sq = await new_seq(gap_ms=50)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    status, _ = await sq.submit(transfer(10**12, ts(23, 2), 10))
    assert status == 200 and loop.time() - t0 < 0.5
    assert sq.given_up == [(2, 10**12 - 1)]
    assert await sq.submit(transfer(5, ts(23, 1), 10)) == (409, {"error": "STALE_SEQ"})


async def test_late_copy_is_stale_while_night_is_busy(monkeypatch):
    """A missing slot times out one gap after a later event arrived, even when the
    night is still busy on an earlier event (here: a money event waiting for a slow
    compile), so its late copy gets STALE_SEQ, not a fresh answer."""
    import app.sequencer as sequencer
    monkeypatch.setattr(sequencer, "LATE_COPY_MARGIN_S", 0.05)
    gate = asyncio.Event()

    async def slow(raw):
        await gate.wait()
        return await stub_compiler({})(raw)

    st = start([rule("H")], gap_ms=100)
    sq = Sequencer(Session(st, compile_fn=slow))
    assert (await sq.submit(st))[0] == 200
    busy = asyncio.ensure_future(sq.submit(transfer(2, ts(23, 1), 10)))  # waits on the compile
    later_ev = asyncio.ensure_future(sq.submit(sim_swap(4, ts(23, 3))))  # seq 3 is lost
    await asyncio.sleep(0.25)
    assert await sq.submit(transfer(3, ts(23, 2), 10)) == (409, {"error": "STALE_SEQ"})
    gate.set()
    assert (await busy)[0] == 200 and (await later_ev)[0] == 200
    assert [h.ev["seq"] for h in sq.session.history] == [1, 2, 4]


async def test_rules_update_compiles_on_arrival():
    calls = []
    st = start([rule("H")], gap_ms=300)
    sq = Sequencer(Session(st, compile_fn=stub_compiler(HOLD_TABLE, calls)))
    assert (await sq.submit(st))[0] == 200
    upd = {"session_id": "S-T", "seq": 3, "type": "RULES_UPDATE", "ts": ts(23, 0), "received_at": ts(23, 0),
           "rules": {"version": "2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [rule("H")]}}
    fut = asyncio.ensure_future(sq.submit(upd))  # seq 2 is missing: it waits a gap
    await asyncio.sleep(0.05)
    assert len(calls) == 2  # already compiling while it waits its turn
    assert (await fut)[0] == 200
    assert len(calls) == 2  # adopted, not compiled twice


async def test_duplicate_ignores_unlisted_fields_and_null_optional():
    sq = await new_seq()
    ev = transfer(2, ts(23, 1), 10)
    ev.pop("memo", None)
    first = await sq.submit(ev)
    again = copy.deepcopy(ev)
    again["x_trace"] = "abc"
    again["memo"] = None
    assert await sq.submit(again) == first
    changed = copy.deepcopy(ev)
    changed["amount"] = 11
    assert await sq.submit(changed) == (409, {"error": "PAYLOAD_MISMATCH"})


async def test_rush_of_30_concurrent_debits_never_overdraws():
    sq = await new_seq()
    evs = [transfer(i, ts(23, i // 60, ss=i % 60), 4000) for i in range(2, 32)]
    results = await asyncio.gather(*(later(0.001 * ((i * 7) % 30), sq.submit(e)) for i, e in enumerate(evs)))
    approved = [r for _, r in results if r["decision"] == "APPROVE"]
    assert len(approved) == 20  # 80000 / 4000
    assert all(r["balance_after"] >= 0 for _, r in results)
    assert sq.session.accounts["A-1"].available == 0


# --------------------------------------------------------------- HTTP layer
@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setattr(engine, "_default_compile_fn", lambda: stub_compiler(NIGHT0_TABLE))
    main.SESSIONS.clear()
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


async def test_http_night0_with_ooo_wave(client):
    by_seq = {e["seq"]: e for e in N0_EVENTS}

    async def send(seq, delay=0.0):
        await asyncio.sleep(delay)
        r = await client.post("/decide", json=by_seq[seq])
        return seq, r.status_code, r.json()

    out = [await send(1), await send(2)]
    out += await asyncio.gather(send(4), send(3, 0.05))
    for s in (5, 6, 7):
        out.append(await send(s))
    for seq, status, body in out:
        exp_status, exp = N0_EXPECTED[seq]
        assert status == exp_status and graded_diff(body, exp) == [], seq


async def test_http_unknown_session_and_account(client):
    assert (await client.post("/decide", json=transfer(2, ts(23, 0), 1, sid="NOPE"))).json() == \
        {"error": "UNKNOWN_SESSION"}
    await client.post("/decide", json=start([], sid="S-H"))
    r = await client.post("/decide", json=transfer(2, ts(23, 0), 1, sid="S-H", acct="A-404"))
    assert (r.status_code, r.json()) == (400, {"error": "UNKNOWN_ACCOUNT"})
    r = await client.post("/decide", json=transfer(2, ts(23, 0), 1, sid="S-H", cp="A-404", rail="INTERNAL"))
    assert (r.status_code, r.json()) == (400, {"error": "UNKNOWN_ACCOUNT"})


async def test_http_invalid_does_not_take_turn(client):
    await client.post("/decide", json=start([], sid="S-I"))
    bad = transfer(2, ts(23, 0), 1, sid="S-I")
    bad["amount"] = True
    r = await client.post("/decide", json=bad)
    assert (r.status_code, r.json()) == (400, {"error": "INVALID_FIELD"})
    r = await client.post("/decide", json=transfer(2, ts(23, 0), 1, sid="S-I"))
    assert r.status_code == 200 and r.json()["decision"] == "APPROVE"


async def test_ended_and_idle_nights_are_evicted(client):
    st = start([], sid="S-OLD")
    assert (await client.post("/decide", json=st)).status_code == 200
    end = {"session_id": "S-OLD", "seq": 2, "type": "SESSION_END", "ts": ts(23, 0), "received_at": ts(23, 0)}
    assert (await client.post("/decide", json=end)).json()["decision"] == "ACK"
    st2 = start([], sid="S-LIVE")
    assert (await client.post("/decide", json=st2)).status_code == 200
    loop = asyncio.get_running_loop()
    assert main.evict(loop.time()) == 0  # nothing old enough yet
    main.SESSIONS["S-OLD"].session.ended_at -= main.ENDED_TTL_S + 1
    assert main.evict(loop.time()) == 1
    assert set(main.SESSIONS) == {"S-LIVE"}
    main.SESSIONS["S-LIVE"].last_seen -= main.IDLE_TTL_S + 1
    assert main.evict(loop.time()) == 1 and not main.SESSIONS
    r = await client.post("/decide", json=transfer(3, ts(23, 1), 10, sid="S-OLD"))
    assert (r.status_code, r.json()) == (400, {"error": "UNKNOWN_SESSION"})
    stats = (await client.get("/api/stats")).json()
    assert stats["evicted"] >= 2 and "rss_mb" in stats and stats["requests"] >= 4
