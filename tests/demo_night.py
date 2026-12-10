"""Play a busier demo night (real English rules, a mid-night rules update,
account takeover, mule fan-in, card testing, an analyst verdict) against a
running service, for the console and the explanation video.

    python tests/demo_night.py --base-url https://night-watch-production-3aad1bb7.up.railway.app

Not a correctness test: it prints each decision so you can read the night.
"""
from __future__ import annotations

import argparse
import uuid

import httpx

RULES_1 = {
    "version": "DEMO-1",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {"id": "R-ATO-01", "priority": 10, "enabled": True,
         "text": "If the customer's SIM was swapped 30 minutes ago or less and it's a transfer to a payee "
                 "they have never paid before, decline it as an account takeover, freeze the account, and "
                 "don't check any further rules."},
        {"id": "R-MULE-01", "priority": 20, "enabled": True,
         "text": "Hold it for the analysts as mule activity when the number of different accounts that sent "
                 "transfers to this payee account in the 15 minutes before this event, counting this one, "
                 "is 3 or more, and keep checking the rest."},
        {"id": "R-CARD-01", "priority": 30, "enabled": True,
         "text": "If the same card already made 3 or more card payments of 100 Taka or less in the 10 minutes "
                 "before this one, decline it as card testing and keep checking the rest."},
    ],
}
RULES_2 = {
    "version": "DEMO-2",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": RULES_1["rules"] + [
        {"id": "R-SES-01", "priority": 15, "enabled": True,
         "text": "Hold it for the analysts as a social engineering scam when both of these are true: the "
                 "customer is elderly, and the memo contains any of these, ignoring case: \"police\", \"otp\", "
                 "\"bkash agent\". Keep checking the rest."},
    ],
}

CUSTOMERS = {
    "C-201": ("SALARIED", "26-35", 35000, "Rajshahi"),
    "C-202": ("STUDENT", "18-25", 6000, "Dhaka"),
    "C-203": ("BUSINESS", "36-45", 90000, "Chattogram"),
    "C-204": ("GENERAL", "26-35", 20000, "Khulna"),
    "C-205": ("ELDERLY", "60+", 12000, "Rajshahi"),
}


def cust(cid: str) -> dict:
    seg, age, avg, home = CUSTOMERS[cid]
    return {"id": cid, "segment": seg, "age_band": age, "avg_monthly_out": avg, "home_geo": home,
            "account_age_days": 1200, "last_active_days": 1}


def acct(cid: str) -> str:
    return "A-" + cid[2:]


def build(sid: str) -> list[dict]:
    evs: list[dict] = []

    def add(minute: int, typ: str, **fields):
        h, m = 22 + (40 + minute) // 60, (40 + minute) % 60
        ts = f"2026-12-10T{h:02d}:{m:02d}:00+06:00"
        evs.append({"session_id": sid, "seq": len(evs) + 1, "type": typ, "ts": ts, "received_at": ts, **fields})

    def transfer(minute, cid, amount, cp, first_seen=None, memo=None, rail="NPSB"):
        add(minute, "TRANSFER", customer=cust(cid), account_id=acct(cid), amount=amount, rail=rail,
            device_id="D-" + cid[2:], geo=CUSTOMERS[cid][3],
            counterparty={"account_id": cp, "bank": "Eastern Bank", "name": "Payee " + cp,
                          "first_seen": first_seen}, memo=memo)

    def card(minute, cid, amount, card_id="CARD-77"):
        add(minute, "CARD_TXN", customer=cust(cid), account_id=acct(cid), amount=amount, card_id=card_id,
            merchant={"id": "M-1", "category": "DIGITAL_GOODS", "country": "BD"}, entry_mode="ONLINE")

    add(0, "SESSION_START", config={
        "night_start": "2026-12-10T22:30:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": 3, "gap_timeout_ms": 1500,
        "accounts": [{"account_id": acct(c), "customer_id": c, "balance": b}
                     for c, b in zip(CUSTOMERS, [60000, 15000, 250000, 40000, 30000])],
        "rules": RULES_1})
    add(1, "SALARY_CREDIT", customer=cust("C-201"), account_id="A-201", amount=45000, source="Rajshahi Jute Mills")
    transfer(2, "C-201", 3000, "X-501", first_seen="2026-03-02", memo="bazar")
    transfer(3, "C-202", 2500, "X-900", memo="tuition")
    transfer(4, "C-204", 4000, "X-900", memo="loan return")
    transfer(5, "C-203", 7000, "X-900", memo="invest bonus")          # 3rd sender in 15 min -> mule hold
    card(6, "C-202", 40)
    card(7, "C-202", 60)
    card(8, "C-202", 90)
    card(9, "C-202", 3500)                                             # card testing -> decline
    add(10, "LOGIN", customer=cust("C-201"), device_id="D-ff09", geo="Dhaka", success=False)
    add(11, "SIM_SWAP", customer=cust("C-201"))
    transfer(14, "C-201", 52000, "X-777")                              # new payee after SIM swap -> ATO, freeze
    transfer(15, "C-201", 1000, "X-501", first_seen="2026-03-02")      # frozen
    add(16, "SALARY_CREDIT", customer=cust("C-201"), account_id="A-201", amount=5000, source="Bonus")
    add(18, "RULES_UPDATE", rules=RULES_2)
    transfer(20, "C-205", 18000, "X-313", memo="Police case fee, urgent")  # elderly + memo -> SES hold
    add(22, "REMITTANCE_IN", customer=cust("C-205"), account_id="A-205", amount=25000, source_country="Malaysia")
    add(24, "ANALYST_VERDICT", ref_seq=6, verdict="FRAUD")             # mule hold released, payee confirmed
    transfer(26, "C-204", 1500, "X-900", memo="again")
    transfer(28, "C-203", 2000, "A-204", rail="INTERNAL", first_seen="2025-11-20", memo="rent share")
    add(30, "SESSION_END")
    return evs


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="https://night-watch-production-3aad1bb7.up.railway.app")
    args = ap.parse_args()
    sid = f"S-DEMO-{uuid.uuid4().hex[:4].upper()}"
    with httpx.Client(base_url=args.base_url, timeout=15) as c:
        for ev in build(sid):
            r = c.post("/decide", json=ev)
            b = r.json()
            extra = ""
            if "balance_after" in b:
                extra = f" {b.get('reason_codes')} {b.get('matched_rules')} balance {b.get('balance_after')}"
            print(f"seq {ev['seq']:>2} {ev['type']:<15} {r.status_code} {b.get('decision', b)}{extra}")
    print(f"session {sid}: open {args.base_url}/ to see it")


if __name__ == "__main__":
    main()
