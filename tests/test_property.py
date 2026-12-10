"""Order-independence: a night delivered shuffled, concurrently and with
duplicates must get exactly the answers it gets when delivered in order."""
import asyncio
import copy
import random

import pytest

from app.engine import Session
from app.sequencer import Sequencer
from tests.helpers import credit, cust, rule, start, stub_compiler, transfer, verdict

RULES = [rule("R-MULE", 30), rule("R-ATO", 10), rule("R-SES", 20)]
TABLE = {
    "R-ATO": ({"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                       {"fact": "counterparty.is_new", "op": "eq", "value": True},
                       {"fact": "event.amount", "op": "gte", "value": 6000}]},
              "DECLINE", "ACCOUNT_TAKEOVER", True, True),
    "R-SES": ({"fact": "f.failed_logins_30m", "op": "gte", "value": 2},
              "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
    "R-MULE": ({"any": [{"fact": "f.out_count_10m", "op": "gte", "value": 4},
                        {"fact": "f.senders_15m", "op": "gte", "value": 3}]},
               "HOLD", "MULE_ACTIVITY", False, False),
}
ACCOUNTS = (("A-1", "C-1", 50000), ("A-2", "C-2", 20000), ("A-3", "C-3", 9000))


def ts_at(seq: int) -> str:
    total = 23 * 3600 + seq * 20
    return f"2026-12-10T{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}+06:00"


def gen_night(seed: int) -> list[dict]:
    rnd = random.Random(seed)
    evs = [start(RULES, capacity=3, sid="P", gap_ms=2000, accounts=ACCOUNTS)]
    owners = {"A-1": "C-1", "A-2": "C-2", "A-3": "C-3"}
    for seq in range(2, 46):
        when = ts_at(seq)
        roll = rnd.random()
        acct = rnd.choice(list(owners))
        cid = owners[acct]
        if roll < 0.08:
            evs.append({"session_id": "P", "seq": seq, "type": "LOGIN", "ts": when, "received_at": when,
                        "customer": cust(cid), "device_id": "D-x", "geo": "Dhaka", "success": False})
        elif roll < 0.12:
            evs.append({"session_id": "P", "seq": seq, "type": "SIM_SWAP", "ts": when, "received_at": when,
                        "customer": cust(cid)})
        elif roll < 0.18:
            evs.append(credit(seq, when, rnd.choice([1000, 5000]), acct=acct, sid="P"))
            evs[-1]["customer"] = cust(cid)
        elif roll < 0.24 and seq > 5:
            evs.append(verdict(seq, when, rnd.randrange(2, seq), rnd.choice(["FRAUD", "LEGIT"]), sid="P"))
        else:
            cp = rnd.choice(["X-1", "X-2", "A-2", "A-3"])
            rail = "INTERNAL" if cp.startswith("A-") else "NPSB"
            if cp == acct:
                cp, rail = "X-1", "NPSB"
            evs.append(transfer(seq, when, rnd.choice([4000, 4000, 6500, 12000]), cp=cp, rail=rail,
                                acct=acct, cid=cid, sid="P",
                                first_seen=rnd.choice([None, "2026-01-02"])))
    end = 46
    evs.append({"session_id": "P", "seq": end, "type": "SESSION_END", "ts": ts_at(end), "received_at": ts_at(end)})
    return evs


async def run_in_order(evs):
    sq = Sequencer(Session(evs[0], compile_fn=stub_compiler(TABLE)))
    out = {}
    for ev in evs:
        out[ev["seq"]] = await sq.submit(copy.deepcopy(ev))
    return out, sq


async def run_shuffled(evs, seed):
    rnd = random.Random(seed * 7 + 1)
    sq = Sequencer(Session(evs[0], compile_fn=stub_compiler(TABLE)))
    out = {1: await sq.submit(copy.deepcopy(evs[0]))}
    rest = evs[1:]
    order = []
    for i in range(0, len(rest), 6):
        block = rest[i:i + 6]
        rnd.shuffle(block)
        order += block
    dups = rnd.sample(rest, 4)

    async def send(ev, delay):
        await asyncio.sleep(delay)
        return ev["seq"], await sq.submit(copy.deepcopy(ev))

    tasks = [send(ev, 0.002 * i) for i, ev in enumerate(order)]
    tasks += [send(ev, 0.002 * len(order) + 0.01 * j) for j, ev in enumerate(dups)]
    results = await asyncio.gather(*tasks)
    seen = {}
    for seq, res in results:
        if seq in seen:
            assert res == seen[seq], f"duplicate seq {seq} answered differently"
        seen[seq] = res
    out.update(seen)
    return out, sq


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
async def test_shuffled_equals_in_order(seed):
    evs = gen_night(seed)
    a, sa = await run_in_order(evs)
    b, sb = await run_shuffled(evs, seed)
    assert set(a) == set(b)
    for seq in a:
        assert a[seq] == b[seq], f"seq {seq} differs: {a[seq]} vs {b[seq]}"
    for acct in sa.session.accounts:
        assert sa.session.accounts[acct].available == sb.session.accounts[acct].available
    assert all(r[1].get("balance_after", 0) >= 0 for r in a.values())
    decisions = {r[1]["decision"] for r in a.values()}
    assert {"APPROVE", "HOLD"} <= decisions  # the generator actually exercises the rules
