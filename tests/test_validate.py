import copy
import json
from pathlib import Path

import pytest

from app.validate import validate_event

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "night0.json").read_text())
EVENTS = {d["event"]["seq"]: d["event"] for d in FIXTURE["deliveries"]}

MISSING = "MISSING_FIELD"
INVALID = "INVALID_FIELD"
UNKNOWN = "UNKNOWN_TYPE"

CUSTOMER = {
    "id": "C-113", "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
    "home_geo": "Rajshahi", "account_age_days": 1460, "last_active_days": 1,
}


def env(seq, type_, **fields):
    ev = {
        "session_id": "S-014", "seq": seq, "type": type_,
        "ts": "2026-12-10T23:20:00+06:00", "received_at": "2026-12-10T23:20:03+06:00",
    }
    ev.update(fields)
    return ev


# One hand-built valid sample for every type that night0 does not cover.
SAMPLES = {
    "ANALYST_VERDICT": env(8, "ANALYST_VERDICT", ref_seq=6, verdict="FRAUD"),
    "BENEFICIARY_ADD": env(9, "BENEFICIARY_ADD", customer=CUSTOMER,
                           beneficiary={"account_id": "X-9", "bank": "City Bank", "name": "Karim"}),
    "BILL_PAY": env(10, "BILL_PAY", customer=CUSTOMER, account_id="A-113", amount=1200,
                    biller_category="ELECTRICITY"),
    "CARD_TXN": env(11, "CARD_TXN", customer=CUSTOMER, account_id="A-113", amount=99, card_id="K-1",
                    merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}, entry_mode="ONLINE"),
    "DEVICE_CHANGE": env(12, "DEVICE_CHANGE", customer=CUSTOMER, old_device_id="D-1", new_device_id="D-2"),
    "MFS_CASHOUT": env(13, "MFS_CASHOUT", customer=CUSTOMER, account_id="A-113", amount=5000,
                       agent_id="AG-7", geo="Dhaka", memo="taka lagbe"),
    "PASSWORD_RESET": env(14, "PASSWORD_RESET", customer=CUSTOMER, device_id="D-2", method="SMS_OTP"),
    "REMITTANCE_IN": env(15, "REMITTANCE_IN", customer=CUSTOMER, account_id="A-113", amount=20000,
                         source_country="AE"),
    "SALARY_CREDIT": env(16, "SALARY_CREDIT", customer=CUSTOMER, account_id="A-113", amount=60000,
                         source="ACME Ltd"),
}


def tx():
    return copy.deepcopy(EVENTS[6])


def start():
    return copy.deepcopy(EVENTS[1])


def all_samples():
    out = [copy.deepcopy(e) for e in EVENTS.values()]
    out += [copy.deepcopy(e) for e in SAMPLES.values()]
    return out


def leaf_paths(obj, prefix=()):
    """Every key path in nested dicts/lists, e.g. ('customer', 'segment'), ('config', 'accounts', 0, 'balance')."""
    if isinstance(obj, dict):
        items = obj.items()
    elif isinstance(obj, list):
        items = enumerate(obj)
    else:
        return
    for k, v in items:
        p = prefix + (k,)
        yield p
        # Do not descend into free-form rulesets; validate only checks they are objects.
        if k != "rules":
            yield from leaf_paths(v, p)


def get_parent(ev, path):
    cur = ev
    for k in path[:-1]:
        cur = cur[k]
    return cur


# ---- Plan Task 2 tests ----

def test_night0_events_valid():
    for d in FIXTURE["deliveries"]:
        assert validate_event(copy.deepcopy(d["event"])) is None, d["event"]["seq"]


def test_missing_and_null():
    e = tx(); del e["amount"]
    assert validate_event(e) == MISSING
    e = tx(); e["geo"] = None
    assert validate_event(e) == MISSING
    e = tx(); del e["customer"]["segment"]
    assert validate_event(e) == MISSING


def test_memo_optional():
    e = tx(); del e["memo"]
    assert validate_event(e) is None
    e = tx(); e["memo"] = None
    assert validate_event(e) is None


def test_first_seen_key_required():
    e = tx(); del e["counterparty"]["first_seen"]
    assert validate_event(e) == MISSING
    e = tx(); e["counterparty"]["first_seen"] = None
    assert validate_event(e) is None
    e = tx(); e["counterparty"]["first_seen"] = "2026-13-01"
    assert validate_event(e) == INVALID


def test_bool_and_float_not_int():
    for v in (True, 5.0, 0, -1):
        e = tx(); e["amount"] = v
        assert validate_event(e) == INVALID, v
    e = tx(); e["seq"] = True
    assert validate_event(e) == INVALID


def test_enums():
    e = tx(); e["rail"] = "SWIFT"
    assert validate_event(e) == INVALID
    e = tx(); e["customer"]["age_band"] = "60"
    assert validate_event(e) == INVALID
    e = copy.deepcopy(SAMPLES["ANALYST_VERDICT"]); e["verdict"] = "MAYBE"
    assert validate_event(e) == INVALID


def test_timestamps():
    for bad in ("2026-12-10 23:20:00", "2026-02-30T10:00:00+06:00", "2026-12-10T17:20:00Z"):
        e = tx(); e["ts"] = bad
        assert validate_event(e) == INVALID, bad
    e = tx(); e["received_at"] = "2026-12-10T23:19:59+06:00"
    assert validate_event(e) == INVALID


def test_unknown_type():
    e = tx(); e["type"] = "WIRE"
    assert validate_event(e) == UNKNOWN
    e = tx(); del e["type"]
    assert validate_event(e) == MISSING


def test_session_start_config():
    e = start(); del e["config"]["gap_timeout_ms"]
    assert validate_event(e) == MISSING
    e = start(); e["config"]["accounts"][0]["balance"] = "x"
    assert validate_event(e) == INVALID


def test_extra_fields_ignored():
    e = tx(); e["foo"] = 1
    assert validate_event(e) is None


# ---- Additional coverage ----

def test_all_samples_valid():
    for e in SAMPLES.values():
        assert validate_event(copy.deepcopy(e)) is None, e["type"]


OPTIONAL = {("memo",)}
NULLABLE = {("counterparty", "first_seen")}


def _required_paths():
    cases = []
    for e in all_samples():
        for p in leaf_paths(e):
            if p in OPTIONAL or isinstance(p[-1], int):
                continue
            cases.append((e, p))
    return cases


@pytest.mark.parametrize("ev,path", _required_paths(),
                         ids=lambda x: x["type"] if isinstance(x, dict) else ".".join(map(str, x)))
def test_every_required_field_absent_or_null(ev, path):
    e = copy.deepcopy(ev)
    del get_parent(e, path)[path[-1]]
    assert validate_event(e) == MISSING
    e = copy.deepcopy(ev)
    get_parent(e, path)[path[-1]] = None
    assert validate_event(e) == (None if path in NULLABLE else MISSING)


@pytest.mark.parametrize("ev", all_samples(), ids=lambda e: e["type"])
def test_nested_block_not_object(ev):
    for key in ("customer", "counterparty", "merchant", "beneficiary", "config", "rules"):
        if key in ev:
            for bad in ([], "x", 1, True):
                e = copy.deepcopy(ev); e[key] = bad
                assert validate_event(e) == INVALID, (key, bad)


def test_type_not_string_is_unknown():
    for bad in (5, ["TRANSFER"], {"x": 1}, True, "transfer", ""):
        e = tx(); e["type"] = bad
        assert validate_event(e) == UNKNOWN, bad


def test_type_null_is_missing():
    e = tx(); e["type"] = None
    assert validate_event(e) == MISSING


def test_envelope_types():
    for field, bad in (("session_id", 14), ("seq", 0), ("seq", -3), ("seq", "6"), ("seq", 6.0),
                       ("ts", 1765387200), ("received_at", "2026-12-10T23:20:03+0600")):
        e = tx(); e[field] = bad
        assert validate_event(e) == INVALID, (field, bad)


def test_received_equal_ts_ok_and_big_ints():
    e = tx(); e["received_at"] = e["ts"]
    assert validate_event(e) is None
    e = tx(); e["amount"] = 2 ** 63 + 5; e["seq"] = 2 ** 40
    assert validate_event(e) is None


def test_empty_strings_valid():
    e = tx(); e["memo"] = ""; e["geo"] = ""; e["counterparty"]["name"] = ""; e["session_id"] = ""
    assert validate_event(e) is None


def test_memo_wrong_type():
    for t in ("TRANSFER", "MFS_CASHOUT"):
        e = tx() if t == "TRANSFER" else copy.deepcopy(SAMPLES["MFS_CASHOUT"])
        e["memo"] = 5
        assert validate_event(e) == INVALID


def test_first_seen_values():
    for bad in ("2026-02-30", "2026/12/01", "26-12-01", 20261201, "2026-12-01T00:00:00+06:00"):
        e = tx(); e["counterparty"]["first_seen"] = bad
        assert validate_event(e) == INVALID, bad
    e = tx(); e["counterparty"]["first_seen"] = "2026-12-01"
    assert validate_event(e) is None


def test_customer_values():
    for field, bad in (("segment", "RICH"), ("segment", 1), ("age_band", "60+ "), ("account_age_days", -1),
                       ("last_active_days", 1.5), ("avg_monthly_out", -5), ("avg_monthly_out", False),
                       ("id", 113), ("home_geo", ["Rajshahi"])):
        e = tx(); e["customer"][field] = bad
        assert validate_event(e) == INVALID, (field, bad)
    for seg in ("STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"):
        e = tx(); e["customer"]["segment"] = seg
        assert validate_event(e) is None
    for band in ("18-25", "26-35", "36-45", "46-59", "60+"):
        e = tx(); e["customer"]["age_band"] = band
        assert validate_event(e) is None
    e = tx(); e["customer"]["avg_monthly_out"] = 0; e["customer"]["account_age_days"] = 0
    assert validate_event(e) is None


def test_per_type_values():
    bad_cases = [
        ("ANALYST_VERDICT", "ref_seq", 0), ("ANALYST_VERDICT", "ref_seq", True), ("ANALYST_VERDICT", "verdict", "fraud"),
        ("BILL_PAY", "biller_category", 3), ("CARD_TXN", "entry_mode", "ATM"), ("CARD_TXN", "card_id", 1),
        ("DEVICE_CHANGE", "new_device_id", 7), ("MFS_CASHOUT", "agent_id", 7),
        ("PASSWORD_RESET", "method", False), ("REMITTANCE_IN", "source_country", {}),
        ("SALARY_CREDIT", "source", 1), ("SALARY_CREDIT", "account_id", 113),
        ("REMITTANCE_IN", "amount", "20000"),
    ]
    for t, field, bad in bad_cases:
        e = copy.deepcopy(SAMPLES[t]); e[field] = bad
        assert validate_event(e) == INVALID, (t, field, bad)
    e = copy.deepcopy(SAMPLES["CARD_TXN"]); e["entry_mode"] = "POS"
    assert validate_event(e) is None
    e = copy.deepcopy(SAMPLES["ANALYST_VERDICT"]); e["verdict"] = "LEGIT"
    assert validate_event(e) is None


def test_login_success_must_be_bool():
    for bad in (0, 1, "false"):
        e = copy.deepcopy(EVENTS[2]); e["success"] = bad
        assert validate_event(e) == INVALID, bad
    e = copy.deepcopy(EVENTS[2]); e["success"] = True
    assert validate_event(e) is None


def test_transfer_rails_and_blocks():
    for rail in ("NPSB", "BEFTN", "RTGS", "INTERNAL"):
        e = tx(); e["rail"] = rail
        assert validate_event(e) is None
    e = tx(); e["counterparty"]["bank"] = 1
    assert validate_event(e) == INVALID
    e = copy.deepcopy(SAMPLES["CARD_TXN"]); e["merchant"]["country"] = 1
    assert validate_event(e) == INVALID
    e = copy.deepcopy(SAMPLES["BENEFICIARY_ADD"]); e["beneficiary"]["name"] = 1
    assert validate_event(e) == INVALID


def test_session_start_config_values():
    bad_cases = [
        ("night_start", "2026-12-10T22:30:00"), ("night_end", 5),
        ("hold_capacity_per_hour", -1), ("hold_capacity_per_hour", 2.0),
        ("gap_timeout_ms", 0), ("gap_timeout_ms", True),
        ("accounts", {"account_id": "A-1"}), ("accounts", "A-113"),
    ]
    for field, bad in bad_cases:
        e = start(); e["config"][field] = bad
        assert validate_event(e) == INVALID, (field, bad)
    e = start(); e["config"]["hold_capacity_per_hour"] = 0
    assert validate_event(e) is None
    e = start(); e["config"]["accounts"] = []
    assert validate_event(e) is None
    for bad in ("A-113", None, 5, []):
        e = start(); e["config"]["accounts"].append(bad)
        assert validate_event(e) == INVALID, bad
    for field, bad in (("account_id", 113), ("customer_id", 113), ("balance", -1), ("balance", 1.5)):
        e = start(); e["config"]["accounts"][0][field] = bad
        assert validate_event(e) == INVALID, (field, bad)
    e = start(); e["config"]["accounts"][0]["balance"] = 0
    assert validate_event(e) is None


def test_session_end_needs_only_envelope():
    e = copy.deepcopy(EVENTS[7])
    assert set(e) == {"session_id", "seq", "type", "ts", "received_at"}
    assert validate_event(e) is None
