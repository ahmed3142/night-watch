import json
from datetime import datetime, timedelta
from pathlib import Path

from app.facts import FactContext, make_resolver
from app.model import DHAKA, HistEvent, parse_ts

FIXTURE = Path(__file__).parent / "fixtures" / "night0.json"
BASE = datetime(2026, 12, 10, 23, 0, 0, tzinfo=DHAKA)


def at(m=0, s=0) -> str:
    """Timestamp m minutes and s seconds after 2026-12-10T23:00:00+06:00."""
    return (BASE + timedelta(minutes=m, seconds=s)).isoformat()


def H(events):
    return [HistEvent(parse_ts(e["ts"]), e) for e in events]


def R(ev, history=(), avail=0, fraud=()):
    return make_resolver(ev, parse_ts(ev["ts"]), H(history), FactContext(avail, set(fraud)))


def cust(cid="C-1", avg=30000, home="Dhaka"):
    return {"id": cid, "segment": "SALARIED", "age_band": "26-35", "account_age_days": 100,
            "last_active_days": 1, "avg_monthly_out": avg, "home_geo": home}


def _env(typ, m, s, cid="C-1", **fields):
    ev = {"session_id": "S-1", "seq": 0, "type": typ, "ts": at(m, s), "received_at": at(m, s)}
    if cid is not None:
        ev["customer"] = cust(cid)
    ev.update(fields)
    return ev


def transfer(m=0, s=0, amount=1000, account="A-1", cid="C-1", payee="X-1", first_seen=None,
             device="D-1", geo="Dhaka", **extra):
    return _env("TRANSFER", m, s, cid, account_id=account, amount=amount, rail="NPSB",
                device_id=device, geo=geo,
                counterparty={"account_id": payee, "bank": "B", "name": "N", "first_seen": first_seen},
                **extra)


def cashout(m=0, s=0, amount=1000, account="A-1", cid="C-1", agent="AG-1", geo="Dhaka", **extra):
    return _env("MFS_CASHOUT", m, s, cid, account_id=account, amount=amount, agent_id=agent, geo=geo,
                **extra)


def card(m=0, s=0, amount=1000, account="A-1", cid="C-1", card_id="K-1", **extra):
    return _env("CARD_TXN", m, s, cid, account_id=account, amount=amount, card_id=card_id,
                merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}, entry_mode="POS",
                **extra)


def bill(m=0, s=0, amount=1000, account="A-1", cid="C-1"):
    return _env("BILL_PAY", m, s, cid, account_id=account, amount=amount, biller_category="ELECTRICITY")


def login(m=0, s=0, success=False, cid="C-1", device="D-1"):
    return _env("LOGIN", m, s, cid, device_id=device, geo="Dhaka", success=success)


def sim_swap(m=0, s=0, cid="C-1"):
    return _env("SIM_SWAP", m, s, cid)


def device_change(m=0, s=0, cid="C-1", old="D-1", new="D-2", **extra):
    ev = _env("DEVICE_CHANGE", m, s, cid, old_device_id=old, new_device_id=new)
    ev.update(extra)
    return ev


def reset(m=0, s=0, cid="C-1", device="D-1", method="SMS_OTP"):
    return _env("PASSWORD_RESET", m, s, cid, device_id=device, method=method)


def ben_add(m=0, s=0, cid="C-1", payee="X-1"):
    return _env("BENEFICIARY_ADD", m, s, cid,
                beneficiary={"account_id": payee, "bank": "B", "name": "N"})


# ---------------------------------------------------------------- event.<path>

def test_event_paths():
    ev = transfer(amount=700, memo="")
    r = R(ev)
    assert r("event.amount") == 700
    assert r("event.type") == "TRANSFER"
    assert r("event.customer.segment") == "SALARIED"
    assert r("event.counterparty.account_id") == "X-1"
    assert r("event.memo") == ""                      # empty string is present
    assert r("event.counterparty.first_seen") is None  # null is missing
    assert r("event.agent_id") is None                 # absent
    assert r("event.amount.x") is None                 # walk into a non-object
    assert r("event.") is None
    assert r("event") is None


def test_event_paths_null_and_arrays():
    ev = transfer(memo=None, tags=["a", "b"], extra={"n": [{"k": 1}]})
    r = R(ev)
    assert r("event.memo") is None
    assert r("event.tags.0") is None                   # arrays cannot be addressed
    assert r("event.extra.n.0.k") is None


# ---------------------------------------------------------------- built-ins

def test_builtins():
    ev = transfer(m=20, amount=15000)                  # 23:20
    r = R(ev, avail=80000)
    assert r("account.balance") == 80000
    assert r("txn.hour") == 23
    assert r("txn.geo_is_home") is True
    assert r("txn.amount_pct_of_monthly_avg") == 50

    assert R(card())("txn.geo_is_home") is None
    assert R(transfer(geo="Rajshahi"))("txn.geo_is_home") is False
    assert R(cashout(geo="Dhaka"))("txn.geo_is_home") is True

    zero = transfer(amount=15000)
    zero["customer"]["avg_monthly_out"] = 0
    assert R(zero)("txn.amount_pct_of_monthly_avg") == 1500000
    odd = transfer(amount=1001)
    odd["customer"]["avg_monthly_out"] = 3000
    assert R(odd)("txn.amount_pct_of_monthly_avg") == 33  # floor(100100 / 3000)


def test_txn_hour_midnight_and_early():
    ev = transfer()
    ev["ts"] = "2026-12-11T00:05:00+06:00"
    assert R(ev)("txn.hour") == 0
    ev["ts"] = "2026-12-11T09:59:59+06:00"
    assert R(ev)("txn.hour") == 9


def test_counterparty_builtins():
    new = transfer(payee="X-9", first_seen=None)
    r = R(new)
    assert r("counterparty.is_new") is True
    assert r("counterparty.first_seen_days") is None
    assert r("counterparty.confirmed_fraud") is False
    assert R(new, fraud={"X-9"})("counterparty.confirmed_fraud") is True
    assert R(new, fraud={"X-1"})("counterparty.confirmed_fraud") is False

    old = transfer(first_seen="2026-12-01")
    old["ts"] = "2026-12-10T00:30:00+06:00"
    r = R(old)
    assert r("counterparty.is_new") is False
    assert r("counterparty.first_seen_days") == 9


def test_first_seen_days_uses_dhaka_calendar():
    ev = transfer(first_seen="2026-12-10")
    ev["ts"] = "2026-12-10T23:59:59+06:00"
    assert R(ev)("counterparty.first_seen_days") == 0
    ev["ts"] = "2026-12-11T00:00:00+06:00"
    assert R(ev)("counterparty.first_seen_days") == 1


def test_mins_since_beneficiary_add():
    cur = transfer(m=12, payee="X-5")
    assert R(cur, [ben_add(m=0, payee="X-5")])("counterparty.mins_since_beneficiary_add") == 12
    assert R(cur, [ben_add(m=0, payee="X-6")])("counterparty.mins_since_beneficiary_add") is None
    assert R(cur, [ben_add(m=0, cid="C-2", payee="X-5")])(
        "counterparty.mins_since_beneficiary_add") is None
    assert R(cur)("counterparty.mins_since_beneficiary_add") is None
    # the latest add counts; floored minutes
    hist = [ben_add(m=-30, payee="X-5"), ben_add(m=10, s=30, payee="X-5")]
    assert R(cur, hist)("counterparty.mins_since_beneficiary_add") == 1


def test_builtins_only_on_money_out():
    r = R(login(), avail=500)
    for name in ("account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
                 "counterparty.is_new", "counterparty.first_seen_days",
                 "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add"):
        assert r(name) is None, name
    r = R(card(amount=200), avail=500)
    assert r("account.balance") == 500
    assert r("txn.hour") == 23
    assert r("counterparty.is_new") is None            # transfers only
    assert r("counterparty.confirmed_fraud") is None
    assert r("counterparty.mins_since_beneficiary_add") is None
    assert R(bill(), avail=7)("account.balance") == 7
    assert R(cashout())("counterparty.is_new") is None


def test_undefined_names_missing():
    r = R(transfer())
    assert r("UNDEFINED") is None
    assert r("risk.score") is None
    assert r("f.risk_score") is None
    assert r("f.failed_logins_50m") is None
    assert r("f.out_count_60m") is None


# ---------------------------------------------------------------- Night 0

def test_night0_seq6():
    deliveries = json.loads(FIXTURE.read_text())["deliveries"]
    events = {d["event"]["seq"]: d["event"] for d in deliveries}
    history = [events[s] for s in range(1, 6)]
    r = R(events[6], history, avail=80000)
    assert r("f.mins_since_sim_swap") == 15
    assert r("counterparty.is_new") is True
    assert r("f.out_count_10m") == 0
    assert r("f.failed_logins_45m") == 2
    assert r("account.balance") == 80000
    assert r("txn.hour") == 23


# ---------------------------------------------------------------- counts

def test_window_edges():
    cur = transfer(m=45)
    assert R(cur, [login(m=0)])("f.failed_logins_45m") == 1          # exactly 45:00 before
    assert R(cur, [login(m=0, s=-1)])("f.failed_logins_45m") == 0    # 45:01 before
    assert R(cur, [login(m=45)])("f.failed_logins_45m") == 1         # same second: t is included


def test_failed_login_filters_and_keys():
    hist = [login(m=-1, success=False), login(m=-2, success=True), login(m=-3, success=None),
            login(m=-4, success=0), login(m=-5, success=False, cid="C-2"),
            login(m=-24, s=-59, success=False)]
    r = R(transfer(), hist)
    assert r("f.failed_logins_20m") == 1
    assert r("f.failed_25m") == 2
    assert r("f.failed_logins_30m") == 2
    assert r("f.failed_logins_60m") == 2


def test_dev_fail_30m_keyed_by_device():
    hist = [login(m=-1, device="D-1"), login(m=-2, device="D-1", cid="C-2"),
            login(m=-3, device="D-9"), login(m=-4, device="D-1", success=True)]
    assert R(transfer(device="D-1"), hist)("f.dev_fail_30m") == 2


def test_out_counts():
    hist = [transfer(m=-1), cashout(m=-2), card(m=-3), bill(m=-4),
            transfer(m=-5, account="A-2"), login(m=-6), transfer(m=-20), transfer(m=-61)]
    r = R(bill(), hist)
    assert r("f.out_count_10m") == 4
    assert r("f.out_count_15m") == 4
    assert r("f.out_count_20m") == 5
    assert r("f.out_count_25m") == 5
    assert r("f.out_count_30m") == 5
    assert r("f.out_cnt_60m") == 5
    assert r("f.out_count_60m") is None                 # window not defined


def test_card_counts_keyed_by_card():
    hist = [card(m=-1, card_id="K-1"), card(m=-4, card_id="K-1"), card(m=-9, card_id="K-1"),
            card(m=-14, card_id="K-1"), card(m=-29, card_id="K-1"), card(m=-2, card_id="K-2"),
            transfer(m=-1)]
    r = R(card(card_id="K-1"), hist)
    assert r("f.card_cnt_5m") == 2
    assert r("f.card_count_10m") == 3
    assert r("f.card_txn_15m") == 4
    assert r("f.card_30m") == 5


def test_cashout_and_bill_counts():
    hist = [cashout(m=-1), cashout(m=-11), cashout(m=-2, account="A-2", cid="C-1"),
            bill(m=-5), bill(m=-21), cashout(m=-3, account="A-3", cid="C-3")]
    r = R(cashout(), hist)
    assert r("f.cashouts_10m") == 1                     # account key
    assert r("f.cash_count_60m") == 3                   # customer key
    assert r("f.bills_20m") == 1


def test_thresholds():
    hist = [transfer(m=-1, amount=10000), transfer(m=-2, amount=9999),
            cashout(m=-3, amount=20000, device_id="D-1")]
    assert R(transfer(), hist)("f.dev_big_60m") == 2
    hist = [card(m=-1, amount=100), card(m=-2, amount=101), card(m=-3, amount=1)]
    assert R(card(), hist)("f.small_card_10m") == 2


def test_key_missing():
    assert R(transfer(), [card(m=-1)])("f.card_30m") is None
    assert R(cashout(), [transfer(m=-1, amount=50000)])("f.dev_big_60m") is None
    # a prior MFS_CASHOUT carries no device_id, so it never counts
    assert R(transfer(), [cashout(m=-1, amount=50000)])("f.dev_big_60m") == 0
    assert R(card(), [login(m=-1)])("f.dev_fail_30m") is None
    nulled = transfer()
    nulled["device_id"] = None
    assert R(nulled, [transfer(m=-1, amount=50000)])("f.dev_big_60m") is None


def test_empty_counts_are_zero():
    r = R(transfer())
    assert r("f.out_count_10m") == 0
    assert r("f.failed_logins_45m") == 0
    assert r("f.dev_big_60m") == 0
