import json
from datetime import datetime, timedelta
from pathlib import Path

from app.facts import FEATURES, FactContext, is_graded_fact, make_resolver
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
    # MFS_CASHOUT does not define device_id (§7.3); an extra one is ignored (§7.2)
    assert R(transfer(), hist)("f.dev_big_60m") == 1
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


# ---------------------------------------------------------------- mins since

def test_mins_floor():
    assert R(transfer(m=1), [transfer(m=0, s=1)])("f.mins_since_out") == 0   # 59 s
    assert R(transfer(m=1, s=1), [transfer(m=0)])("f.mins_since_out") == 1  # 61 s
    assert R(transfer(m=2), [transfer(m=0)])("f.mins_since_out") == 2       # exactly 120 s


def test_mins_since_uses_latest_matching():
    hist = [login(m=-50, success=True), login(m=-30, success=False), login(m=-10, success=True),
            login(m=-5, success=False, cid="C-2"), login(m=-3, success=None)]
    r = R(transfer(), hist)
    assert r("f.mins_since_login") == 10
    assert r("f.mins_since_fail") == 30
    hist = [sim_swap(m=-90), sim_swap(m=-20), sim_swap(m=-1, cid="C-2"),
            device_change(m=-7), reset(m=-200), reset(m=-4, cid="C-2")]
    r = R(cashout(), hist)
    assert r("f.mins_since_sim_swap") == 20
    assert r("f.mins_since_device_change") == 7
    assert r("f.mins_since_reset") == 200               # no window
    assert r("f.mins_since_out") is None
    assert R(card(), [cashout(m=-3), card(m=-9, account="A-2")])("f.mins_since_out") == 3


# ---------------------------------------------------------------- latest field

def test_last_memo():
    hist = [transfer(m=-10, memo="rent"), transfer(m=-5)]
    assert R(transfer(), hist)("f.last_memo") is None
    hist = [transfer(m=-10, memo="rent"), transfer(m=-5, memo=None)]
    assert R(transfer(), hist)("f.last_memo") is None
    hist = [transfer(m=-10, memo="rent"), transfer(m=-5, memo="")]
    assert R(transfer(), hist)("f.last_memo") == ""
    hist = [transfer(m=-10, memo="rent"), transfer(m=-5, memo="gift", account="A-2"),
            cashout(m=-1, memo="cash")]
    r = R(transfer(), hist)
    assert r("f.last_memo") == "rent"
    assert r("f.last_out_memo") == "cash"
    assert R(transfer())("f.last_memo") is None


def test_last_reset_method_and_new_device():
    hist = [reset(m=-30, method="SMS_OTP"), reset(m=-10, method="CALL_CENTER"),
            reset(m=-1, cid="C-2", method="EMAIL"),
            device_change(m=-20, new="D-7"), device_change(m=-2, new="D-8", cid="C-2")]
    r = R(transfer(), hist)
    assert r("f.last_reset_method") == "CALL_CENTER"
    assert r("f.new_device") == "D-7"
    nodev = device_change(m=-1)
    del nodev["new_device_id"]
    assert R(transfer(), [device_change(m=-20, new="D-7"), nodev])("f.new_device") is None
    assert R(transfer())("f.last_reset_method") is None


# ---------------------------------------------------------------- sums

def test_cust_amt_skips_logins():
    hist = [login(m=-2), login(m=-1, success=True), transfer(m=-3, amount=700)]
    assert R(transfer(), hist)("f.cust_amt_60m") == 700


def test_cust_amt_keyed_by_customer():
    hist = [transfer(m=-3, amount=700), transfer(m=-4, amount=50, account="A-9"),
            transfer(m=-5, amount=1, cid="C-2"), cashout(m=-1, amount=99), transfer(m=-61, amount=5)]
    assert R(cashout(), hist)("f.cust_amt_60m") == 750


def test_out_sums():
    hist = [transfer(m=-1, amount=100), cashout(m=-14, amount=200), card(m=-29, amount=400),
            bill(m=-59, amount=800), transfer(m=-89, amount=1600), transfer(m=-91, amount=3200),
            transfer(m=-2, amount=6400, account="A-2"), login(m=-3)]
    r = R(card(amount=5), hist)
    assert r("f.out_sum_15m") == 300
    assert r("f.out_sum_30m") == 700
    assert r("f.out_sum_60m") == 1500
    assert r("f.out_sum_90m") == 3100
    assert r("f.out_sum_30m_inc") == 705                # current card payment counts
    assert r("f.out_sum_45m") is None                   # window not defined


def test_out_new_sum_90m():
    no_fs = transfer(m=-3, amount=40)
    del no_fs["counterparty"]["first_seen"]
    hist = [transfer(m=-1, amount=10, first_seen=None), transfer(m=-2, amount=20, first_seen="2026-01-01"),
            no_fs, cashout(m=-4, amount=80), transfer(m=-91, amount=160)]
    assert R(transfer(amount=5000), hist)("f.out_new_sum_90m") == 50


# ---------------------------------------------------------------- max

def test_max_amounts():
    hist = [transfer(m=-1, amount=300), transfer(m=-59, amount=900), transfer(m=-61, amount=5000),
            transfer(m=-2, amount=7000, account="A-2"), cashout(m=-3, amount=8000)]
    assert R(transfer(amount=99999), hist)("f.tr_max_60m") == 900
    hist = [cashout(m=-1, amount=100), cashout(m=-45, amount=400), cashout(m=-46, amount=900)]
    assert R(cashout(amount=99999), hist)("f.cash_max_45m") == 400
    hist = [card(m=-1, amount=100), card(m=-30, amount=250), card(m=-31, amount=900)]
    r = R(card(amount=50), hist)
    assert r("f.card_max_30m") == 250
    assert r("f.card_max_120m") == 900


def test_card_max_120m_includes_current():
    assert R(card(amount=1234))("f.card_max_120m") == 1234
    assert R(card(amount=1234))("f.card_max_30m") is None
    assert R(card(amount=1234), [card(m=-5, amount=99)])("f.card_max_120m") == 1234
    assert R(card(amount=10), [card(m=-5, amount=99)])("f.card_max_120m") == 99


def test_empty_values():
    r = R(transfer())
    assert r("f.tr_max_60m") is None
    assert r("f.out_count_10m") == 0
    assert r("f.mins_since_out") is None
    assert r("f.out_sum_60m") == 0
    assert r("f.payers_60m") == 0
    assert r("f.last_out_memo") is None
    assert r("f.cash_max_45m") is None
    assert R(cashout())("f.cust_amt_60m") == 0


# ---------------------------------------------------------------- distinct

def test_current_counts_flags():
    ev = transfer(amount=4321, payee="X-7")
    r = R(ev)
    assert r("f.senders_15m") == 1
    assert r("f.senders_to_cp_60m") == 1
    assert r("f.cp_senders_30m") == 1
    assert r("f.payers_60m") == 0
    assert r("f.out_sum_30m_inc") == 4321


def test_payee_senders():
    hist = [transfer(m=-1, account="A-2", payee="X-7"), transfer(m=-2, account="A-2", payee="X-7"),
            transfer(m=-14, account="A-3", payee="X-7"), transfer(m=-29, account="A-4", payee="X-7"),
            transfer(m=-59, account="A-5", payee="X-7"), transfer(m=-61, account="A-6", payee="X-7"),
            transfer(m=-3, account="A-8", payee="X-8")]
    r = R(transfer(account="A-1", payee="X-7"), hist)
    assert r("f.payers_60m") == 4                       # A-2, A-3, A-4, A-5
    assert r("f.senders_15m") == 3                      # A-2, A-3 + current A-1
    assert r("f.cp_senders_30m") == 4                   # A-2, A-3, A-4 + current
    assert r("f.senders_to_cp_60m") == 5                # A-2..A-5 + current
    # the current sender already in the window is not double counted
    r = R(transfer(account="A-2", payee="X-7"), hist)
    assert r("f.senders_15m") == 2


def test_agents_90m_includes_current():
    hist = [cashout(m=-1, agent="AG-1"), cashout(m=-89, agent="AG-2"), cashout(m=-91, agent="AG-3"),
            cashout(m=-2, agent="AG-4", account="A-2")]
    assert R(cashout(agent="AG-5"), hist)("f.agents_90m") == 3
    assert R(cashout(agent="AG-1"), hist)("f.agents_90m") == 2
    assert R(cashout(agent="AG-5"))("f.agents_90m") == 1
    # a transfer does not qualify itself, but still sees the account's cash-outs
    assert R(transfer(), hist)("f.agents_90m") == 2


def test_include_current_needs_right_type():
    assert R(login())("f.out_sum_30m_inc") is None      # login has no account_id key
    assert R(bill(amount=77))("f.out_sum_30m_inc") == 77
    assert R(transfer(amount=1))("f.card_max_120m") is None  # no card key


def test_distinct_values_of_different_types_differ():
    hist = [cashout(m=-1, agent="1"), cashout(m=-2, agent=1), cashout(m=-3, agent=True),
            cashout(m=-4, agent=1), cashout(m=-5, agent=None)]
    assert R(transfer(), hist)("f.agents_90m") == 3


def test_device_distincts():
    hist = [login(m=-1, cid="C-1", device="D-1"), transfer(m=-2, cid="C-2", device="D-1"),
            login(m=-3, cid="C-3", device="D-1", success=True), login(m=-4, cid="C-4", device="D-2"),
            cashout(m=-5, cid="C-5", device_id="D-1"), login(m=-61, cid="C-6", device="D-1")]
    assert R(transfer(device="D-1"), hist)("f.dev_people_60m") == 3
    hist = [login(m=-1, device="D-1"), login(m=-2, device="D-2"), login(m=-3, device="D-1"),
            transfer(m=-4, device="D-3"), login(m=-5, device="D-4", cid="C-2"), login(m=-61, device="D-5")]
    assert R(cashout(), hist)("f.devices_60m") == 2


# ---------------------------------------------------------------- resolver plumbing

def test_resolver_memoizes():
    history = H([transfer(m=-1)])
    r = make_resolver(transfer(), parse_ts(at()), history, FactContext(0, set()))
    assert r("f.out_count_10m") == 1
    history.append(HistEvent(parse_ts(at()), transfer()))
    assert r("f.out_count_10m") == 1


def test_resolver_ignores_current_event_in_history():
    cur = transfer(amount=500)
    history = H([transfer(m=-1, amount=100)])
    r = make_resolver(cur, parse_ts(cur["ts"]), history, FactContext(0, set()))
    history.append(HistEvent(parse_ts(cur["ts"]), cur))   # engine appends before facts are read
    assert r("f.out_count_10m") == 1
    assert r("f.out_sum_30m_inc") == 600
    r2 = make_resolver(cur, parse_ts(cur["ts"]), history, FactContext(0, set()))
    assert r2("f.out_sum_30m_inc") == 600
    assert r2("f.mins_since_out") == 1


def test_is_graded_fact():
    assert is_graded_fact("f.failed_logins_45m") is True
    assert is_graded_fact("f.failed_logins_50m") is False
    assert is_graded_fact("event.amount") is False
    assert is_graded_fact("UNDEFINED") is False
    assert is_graded_fact("account.balance") is True
    for name in ("txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
                 "counterparty.is_new", "counterparty.first_seen_days",
                 "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add"):
        assert is_graded_fact(name) is True, name
    for n in (20, 30, 45, 60):
        assert is_graded_fact(f"f.failed_logins_{n}m")
    for n in (10, 15, 20, 25, 30):
        assert is_graded_fact(f"f.out_count_{n}m")
    for n in (15, 30, 60, 90):
        assert is_graded_fact(f"f.out_sum_{n}m")
    for name in ("f.out_count_60m", "f.out_sum_45m", "f.failed_logins_25m", "f.failed_30m",
                 "f.out_sum_30m_inc_x", "", "f.", "counterparty.bank"):
        assert is_graded_fact(name) is False, name


def test_feature_table_matches_keyword_table():
    expected = {
        "f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m", "f.card_count_10m",
        "f.card_max_120m", "f.card_max_30m", "f.card_txn_15m", "f.cash_count_60m",
        "f.cash_max_45m", "f.cashouts_10m", "f.cp_senders_30m", "f.cust_amt_60m", "f.dev_big_60m",
        "f.dev_fail_30m", "f.dev_people_60m", "f.devices_60m", "f.failed_25m",
        "f.failed_logins_20m", "f.failed_logins_30m", "f.failed_logins_45m", "f.failed_logins_60m",
        "f.last_memo", "f.last_out_memo", "f.last_reset_method", "f.mins_since_device_change",
        "f.mins_since_fail", "f.mins_since_login", "f.mins_since_out", "f.mins_since_reset",
        "f.mins_since_sim_swap", "f.new_device", "f.out_cnt_60m", "f.out_count_10m",
        "f.out_count_15m", "f.out_count_20m", "f.out_count_25m", "f.out_count_30m",
        "f.out_new_sum_90m", "f.out_sum_30m_inc", "f.out_sum_15m", "f.out_sum_30m",
        "f.out_sum_60m", "f.out_sum_90m", "f.payers_60m", "f.senders_15m", "f.senders_to_cp_60m",
        "f.small_card_10m", "f.tr_max_60m",
    }
    assert set(FEATURES) == expected
    inc = {name for name, spec in FEATURES.items() if spec.include_current}
    assert inc == {"f.agents_90m", "f.card_max_120m", "f.cp_senders_30m", "f.out_sum_30m_inc",
                   "f.senders_15m", "f.senders_to_cp_60m"}


# ---------------------------------------------------------------- extra fields

def test_extra_event_fields_read_missing():
    ev = transfer()
    ev["risk_score"] = 99
    r = R(ev)
    assert r("event.risk_score") is None
    assert r("event.seq") is None
    assert r("event.ts") is None
    assert r("event.session_id") is None
    assert r("event.amount") == ev["amount"]


def test_fields_outside_type_read_missing():
    ev = card()
    ev["geo"] = "Dhaka"
    ev["device_id"] = "D-1"
    r = R(ev)
    assert r("event.geo") is None
    assert r("event.device_id") is None
    assert r("txn.geo_is_home") is None
