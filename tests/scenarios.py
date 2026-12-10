"""Scenario checks against a running server: python tests/scenarios.py [base_url].

Covers validation, all event types, the ledger, the rule engine (via the live compiler),
duplicates, out-of-order delivery, gap timeout, isolation and concurrency.
"""
import asyncio
import json
import sys
import time
import uuid

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
results = []
slowest = [0.0]

def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  -> {detail}"))

def ts(minute):
    h, m = divmod(30 + minute, 60)
    return f"2026-12-10T{22 + h:02d}:{m:02d}:00+06:00" if 22 + h < 24 else f"2026-12-11T{22 + h - 24:02d}:{m:02d}:00+06:00"

CUSTOMER = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
            "home_geo": "Rajshahi", "account_age_days": 1000, "last_active_days": 1}

def cust(cid="C-1"):
    return {**CUSTOMER, "id": cid}

def base(sid, seq, typ, minute):
    return {"session_id": sid, "seq": seq, "received_at": ts(minute), "ts": ts(minute), "type": typ}

def start(sid, accounts, rules, cap=5, gap=1500):
    return {**base(sid, 1, "SESSION_START", 0), "config": {
        "night_start": ts(0), "night_end": "2026-12-11T04:00:00+06:00", "hold_capacity_per_hour": cap,
        "gap_timeout_ms": gap, "accounts": [{"account_id": a, "customer_id": "C-" + a[2:], "balance": b} for a, b in accounts],
        "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": rules}}}

def transfer(sid, seq, minute, amount, account="A-1", payee="X-9", rail="NPSB", first_seen=None, cid="C-1"):
    return {**base(sid, seq, "TRANSFER", minute), "customer": cust(cid), "account_id": account, "amount": amount,
            "rail": rail, "device_id": "D-1", "geo": "Dhaka",
            "counterparty": {"account_id": payee, "bank": "Eastern Bank", "name": "Payee", "first_seen": first_seen}}

def rule(rid, prio, text, enabled=True):
    return {"id": rid, "priority": prio, "enabled": enabled, "text": text}

def sid():
    return "T-" + uuid.uuid4().hex[:8]

async def post(client, body, raw=False):
    t = time.time()
    r = await client.post("/decide", content=body if raw else json.dumps(body), headers={"content-type": "application/json"})
    slowest[0] = max(slowest[0], time.time() - t)
    try: return r.status_code, r.json()
    except Exception: return r.status_code, r.text

async def validation(c):
    r = await c.get("/health")
    check("health 200 ok", r.status_code == 200 and r.json() == {"status": "ok"}, r.text)
    s = sid()
    st, b = await post(c, start(s, [("A-1", 10000)], []))
    check("session start ACK", st == 200 and b["decision"] == "ACK", b)
    good = transfer(s, 2, 5, 100)
    cases = {
        "body []": ("[]", True, "MALFORMED_JSON"), "body \"x\"": ('"x"', True, "MALFORMED_JSON"),
        "not json": ("{oops", True, "MALFORMED_JSON"), "empty body": ("", True, "MALFORMED_JSON"),
        "{}": ({}, False, "MISSING_FIELD"),
        "amount true": ({**good, "amount": True}, False, "INVALID_FIELD"),
        "amount 100.0": ({**good, "amount": 100.0}, False, "INVALID_FIELD"),
        "amount 0": ({**good, "amount": 0}, False, "INVALID_FIELD"),
        "amount -5": ({**good, "amount": -5}, False, "INVALID_FIELD"),
        "amount NaN": (json.dumps(good).replace('"amount": 100', '"amount": NaN'), True, None),
        "bad date": ({**good, "ts": "2026-12-10 23:00"}, False, "INVALID_FIELD"),
        "UTC offset": ({**good, "ts": "2026-12-10T17:00:00+00:00"}, False, "INVALID_FIELD"),
        "bad rail": ({**good, "rail": "SWIFT"}, False, "INVALID_FIELD"),
        "unknown type": ({**good, "type": "TELEPORT"}, False, "UNKNOWN_TYPE"),
        "unknown session": ({**good, "session_id": "nope-" + s}, False, "UNKNOWN_SESSION"),
        "unknown account": ({**good, "account_id": "A-404"}, False, "UNKNOWN_ACCOUNT"),
        "internal to unknown": ({**good, "rail": "INTERNAL", "counterparty": {**good["counterparty"], "account_id": "A-404"}}, False, "UNKNOWN_ACCOUNT"),
        "amount missing": ({k: v for k, v in good.items() if k != "amount"}, False, "MISSING_FIELD"),
        "amount null": ({**good, "amount": None}, False, "MISSING_FIELD"),
        "nested home_geo missing": ({**good, "customer": {k: v for k, v in CUSTOMER.items() if k != "home_geo"}}, False, "MISSING_FIELD"),
        "first_seen key missing": ({**good, "counterparty": {k: v for k, v in good["counterparty"].items() if k != "first_seen"}}, False, "MISSING_FIELD"),
        "success as string": ({**base(s, 2, "LOGIN", 5), "customer": cust(), "device_id": "D-1", "geo": "Dhaka", "success": "no"}, False, "INVALID_FIELD"),
    }
    for name, (body, raw, code) in cases.items():
        st, b = await post(c, body, raw)
        if code is None:
            check(f"400 {name}", st == 400, (st, b))
        else:
            check(f"400 {name} -> {code}", st == 400 and b == {"error": code}, (st, b))
    st, b = await post(c, good)
    check("400s do not take the seq's turn (seq 2 still processes)", st == 200 and b["decision"] == "APPROVE" and b["balance_after"] == 9900, (st, b))
    st, b = await post(c, {**transfer(s, 3, 6, 50), "memo": None})
    check("memo null allowed", st == 200, (st, b))

async def event_types(c):
    s = sid()
    await post(c, start(s, [("A-1", 10000), ("A-2", 0)], []))
    evs = [
        ({**base(s, 2, "LOGIN", 1), "customer": cust(), "device_id": "D-1", "geo": "Dhaka", "success": False}, "ACK", None),
        ({**base(s, 3, "SIM_SWAP", 2), "customer": cust()}, "ACK", None),
        ({**base(s, 4, "DEVICE_CHANGE", 3), "customer": cust(), "old_device_id": "D-1", "new_device_id": "D-2"}, "ACK", None),
        ({**base(s, 5, "PASSWORD_RESET", 4), "customer": cust(), "device_id": "D-2", "method": "OTP"}, "ACK", None),
        ({**base(s, 6, "BENEFICIARY_ADD", 5), "customer": cust(), "beneficiary": {"account_id": "X-9", "bank": "Eastern Bank", "name": "Payee"}}, "ACK", None),
        ({**base(s, 7, "SALARY_CREDIT", 6), "customer": cust(), "account_id": "A-1", "amount": 5000, "source": "Employer Ltd"}, "APPROVE", 15000),
        ({**base(s, 8, "REMITTANCE_IN", 7), "customer": cust(), "account_id": "A-1", "amount": 1000, "source_country": "AE"}, "APPROVE", 16000),
        (transfer(s, 9, 8, 1000), "APPROVE", 15000),
        ({**base(s, 10, "MFS_CASHOUT", 9), "customer": cust(), "account_id": "A-1", "amount": 1000, "agent_id": "AG-1", "geo": "Dhaka"}, "APPROVE", 14000),
        ({**base(s, 11, "CARD_TXN", 10), "customer": cust(), "account_id": "A-1", "amount": 1000, "card_id": "K-1",
          "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"}, "entry_mode": "POS"}, "APPROVE", 13000),
        ({**base(s, 12, "BILL_PAY", 11), "customer": cust(), "account_id": "A-1", "amount": 1000, "biller_category": "ELECTRICITY"}, "APPROVE", 12000),
        (transfer(s, 13, 12, 2000, rail="INTERNAL", payee="A-2"), "APPROVE", 10000),
        ({**base(s, 14, "MFS_CASHOUT", 13), "customer": cust("C-2"), "account_id": "A-2", "amount": 500, "agent_id": "AG-1", "geo": "Dhaka"}, "APPROVE", 1500),
        ({**base(s, 15, "ANALYST_VERDICT", 14), "ref_seq": 9, "verdict": "LEGIT"}, "ACK", None),
        ({**base(s, 16, "SESSION_END", 15)}, "ACK", None),
    ]
    for body, want, bal in evs:
        st, b = await post(c, body)
        ok = st == 200 and b.get("decision") == want and (bal is None or b.get("balance_after") == bal)
        extra = " (internal transfer credited receiver)" if body["seq"] == 14 else ""
        check(f"{body['type']} seq {body['seq']} -> {want}{'' if bal is None else ' balance ' + str(bal)}{extra}", ok, (st, b))

HOLD_5K = "If the amount is 5000 Taka or more, hold it for the analysts as a social engineering scam, and keep checking the rest."
DECLINE_20K = "If the amount is 20000 Taka or more, decline it as an account takeover, freeze the account, and don't check any further rules."

async def ledger(c):
    s = sid()
    st, b = await post(c, start(s, [("A-1", 50000), ("A-2", 0)], [rule("R-HOLD", 20, HOLD_5K), rule("R-BIG", 10, DECLINE_20K)], cap=2))
    check("ledger night compiles (Gemini)", st == 200, (st, b))
    if st != 200: return
    seq = 2
    async def send(body):
        nonlocal seq
        body["seq"] = seq; seq += 1
        return await post(c, body)
    st, b = await send(transfer(s, 0, 1, 1000))
    check("approved transfer deducts", b.get("decision") == "APPROVE" and b.get("balance_after") == 49000, b)
    st, b = await send(transfer(s, 0, 2, 6000))
    check("held transfer reserves", b.get("decision") == "HOLD" and b.get("balance_after") == 43000 and b.get("matched_rules") == ["R-HOLD"], b)
    hold1 = seq - 1
    st, b = await send({**base(s, 0, "ANALYST_VERDICT", 3), "ref_seq": hold1, "verdict": "FRAUD"})
    st, b = await send(transfer(s, 0, 4, 100))
    check("FRAUD verdict releases reserve", b.get("balance_after") == 48900, b)
    st, b = await send(transfer(s, 0, 5, 7000, rail="INTERNAL", payee="A-2"))
    check("second hold in hour", b.get("decision") == "HOLD" and b.get("balance_after") == 41900, b)
    hold2 = seq - 1
    st, b = await send(transfer(s, 0, 6, 8000))
    check("hold capacity: 3rd hold in hour -> APPROVE HOLD_CAPACITY_EXCEEDED, rules kept",
          b.get("decision") == "APPROVE" and b.get("reason_codes") == ["HOLD_CAPACITY_EXCEEDED"] and b.get("matched_rules") == ["R-HOLD"] and b.get("balance_after") == 33900, b)
    st, b = await send({**base(s, 0, "ANALYST_VERDICT", 7), "ref_seq": hold2, "verdict": "LEGIT"})
    st, b = await send({**base(s, 0, "MFS_CASHOUT", 8), "customer": cust("C-2"), "account_id": "A-2", "amount": 100, "agent_id": "AG", "geo": "Dhaka"})
    check("LEGIT verdict on internal hold credits receiver", b.get("balance_after") == 6900, b)
    st, b = await send({**base(s, 0, "ANALYST_VERDICT", 9), "ref_seq": hold2, "verdict": "FRAUD"})
    st, b = await send(transfer(s, 0, 10, 100))
    check("second verdict on closed hold changes nothing", b.get("balance_after") == 33800, b)
    st, b = await send(transfer(s, 0, 11, 25000))
    check("decline + freeze, no balance change", b.get("decision") == "DECLINE" and b.get("actions") == [{"type": "FREEZE", "account_id": "A-1"}]
          and b.get("reason_codes") == ["ACCOUNT_TAKEOVER"] and b.get("balance_after") == 33800, b)
    st, b = await send(transfer(s, 0, 12, 10))
    check("frozen account declines later outgoing", b.get("decision") == "DECLINE" and b.get("reason_codes") == ["ACCOUNT_FROZEN"] and b.get("matched_rules") == [] and b.get("balance_after") == 33800, b)
    st, b = await send({**base(s, 0, "SALARY_CREDIT", 13), "customer": cust(), "account_id": "A-1", "amount": 1000, "source": "Employer"})
    check("salary still credits a frozen account", b.get("decision") == "APPROVE" and b.get("balance_after") == 34800, b)
    s2 = sid()
    await post(c, start(s2, [("A-1", 500)], []))
    st, b = await post(c, transfer(s2, 2, 1, 501))
    check("insufficient funds -> DECLINE, balance kept", b.get("decision") == "DECLINE" and b.get("reason_codes") == ["INSUFFICIENT_FUNDS"] and b.get("balance_after") == 500, b)

async def rules(c):
    s = sid()
    rs = [rule("R-FAIL", 10, "If the customer has failed to log in 2 or more times in the 30 minutes before this event, hold it for the analysts as an account takeover, and keep checking the rest."),
          rule("R-OFF", 15, "If the amount is 1 Taka or more, decline it as card testing, and don't check any further rules.", enabled=False),
          rule("R-MULE", 30, "If the amount is more than 40000 Taka, decline it as mule activity, and keep checking the rest.")]
    st, b = await post(c, start(s, [("A-1", 500000)], rs))
    check("rules night compiles (Gemini)", st == 200, (st, b))
    if st != 200: return
    st, b = await post(c, transfer(s, 2, 1, 40000))
    check("threshold 'more than 40000' does not match 40000; disabled rule ignored; default APPROVE NONE",
          b.get("decision") == "APPROVE" and b.get("reason_codes") == ["NONE"] and b.get("matched_rules") == [], b)
    st, b = await post(c, transfer(s, 3, 2, 40001))
    check("40001 matches 'more than'", b.get("decision") == "DECLINE" and b.get("matched_rules") == ["R-MULE"], b)
    for i, m in ((4, 3), (5, 4)):
        await post(c, {**base(s, i, "LOGIN", m), "customer": cust(), "device_id": "D-1", "geo": "Dhaka", "success": False})
    st, b = await post(c, transfer(s, 6, 5, 100))
    check("2 failed logins -> HOLD ACCOUNT_TAKEOVER", b.get("decision") == "HOLD" and b.get("matched_rules") == ["R-FAIL"], b)
    check("facts list what the rules read", isinstance(b.get("facts"), dict) and b["facts"].get("f.failed_logins_30m") == 2, b.get("facts"))
    st, b = await post(c, transfer(s, 7, 6, 50000))
    check("two non-stop rules match: most severe decision, both reasons in priority order",
          b.get("decision") == "DECLINE" and b.get("matched_rules") == ["R-FAIL", "R-MULE"] and b.get("reason_codes") == ["ACCOUNT_TAKEOVER", "MULE_ACTIVITY"], b)
    await post(c, {**base(s, 8, "SIM_SWAP", 7), "customer": cust()})
    upd = {**base(s, 9, "RULES_UPDATE", 8), "rules": {"version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        rule("R-SIM", 10, "If the customer's SIM was swapped 60 minutes ago or less and it is not the case that the amount is less than 1000 Taka, decline it as an account takeover, freeze the account, and don't check any further rules."),
        rule("R-ANY", 20, "If the amount is 900 Taka or more, or the customer has failed to log in 2 or more times in the 30 minutes before this event, hold it for the analysts as a social engineering scam, and keep checking the rest.")]}}
    st, b = await post(c, upd)
    check("RULES_UPDATE compiles (Gemini)", st == 200 and b.get("decision") == "ACK", (st, b))
    if st != 200: return
    st, b = await post(c, transfer(s, 10, 9, 500))
    check("new rules active; NOT works; OR with history from before the update (failed logins) -> HOLD",
          b.get("decision") == "HOLD" and b.get("matched_rules") == ["R-ANY"], b)
    st, b = await post(c, transfer(s, 11, 10, 2000))
    check("stop rule ends evaluation (SIM swap before update counts) -> DECLINE + FREEZE",
          b.get("decision") == "DECLINE" and b.get("matched_rules") == ["R-SIM"] and b.get("actions") == [{"type": "FREEZE", "account_id": "A-1"}], b)
    bad = {**base(s, 12, "RULES_UPDATE", 11), "rules": {"version": "R-3", "default": {"decision": "APPROVE", "reason": "NONE"},
           "rules": [rule("R-X", 10, "Whenever the moon is full, do something unusual.")]}}
    st, b = await post(c, bad)
    check("uncompilable RULES_UPDATE -> 422 COMPILATION_FAILED", st == 422 and b == {"error": "COMPILATION_FAILED"}, (st, b))
    st, b = await post(c, bad)
    check("its duplicate -> 422 again", st == 422, (st, b))
    st, b = await post(c, {**base(s, 13, "SALARY_CREDIT", 12), "customer": cust(), "account_id": "A-1", "amount": 1, "source": "x"})
    check("night continues after failed update", st == 200, (st, b))

async def ordering(c):
    s = sid()
    await post(c, start(s, [("A-1", 10000)], []))
    first = transfer(s, 2, 1, 1000)
    st1, b1 = await post(c, first)
    st2, b2 = await post(c, {**first, "received_at": ts(30)})
    st3, b3 = await post(c, transfer(s, 3, 2, 1))
    check("duplicate gets identical answer", (st1, b1) == (st2, b2), (b1, b2))
    check("duplicate does not debit twice", b3.get("balance_after") == 8999, b3)
    st, b = await post(c, {**first, "amount": 999})
    check("same seq, different payload -> 409 PAYLOAD_MISMATCH", st == 409 and b == {"error": "PAYLOAD_MISMATCH"}, (st, b))
    # out of order: 5 before 4, plus a duplicate of 5 while it waits
    e4, e5 = transfer(s, 4, 3, 100), transfer(s, 5, 4, 200)
    t5 = asyncio.create_task(post(c, e5)); await asyncio.sleep(0.05)
    t5b = asyncio.create_task(post(c, e5)); await asyncio.sleep(0.05)
    r4 = await post(c, e4); r5 = await t5; r5b = await t5b
    check("out of order: seq 4 processed before 5", r4[1].get("balance_after") == 8899 and r5[1].get("balance_after") == 8699, (r4, r5))
    check("duplicate while buffered -> identical answer", r5 == r5b, (r5, r5b))
    # gap: seq 7 arrives, 6 never does -> 7 processed after the gap timeout, late 6 -> STALE_SEQ
    t = time.time(); r7 = await post(c, transfer(s, 7, 6, 300)); waited = time.time() - t
    check("missing seq given up after gap timeout (~1.5 s)", r7[0] == 200 and 1.3 <= waited <= 4.0, (r7, round(waited, 2)))
    r6 = await post(c, transfer(s, 6, 5, 50))
    check("late copy of given-up seq -> 409 STALE_SEQ", r6 == (409, {"error": "STALE_SEQ"}), r6)

async def isolation(c):
    ids = [sid() for _ in range(5)]
    await asyncio.gather(*(post(c, start(x, [("A-1", 10000)], [])) for x in ids))
    res = await asyncio.gather(*(post(c, transfer(x, 2, 1, 1000 * (i + 1))) for i, x in enumerate(ids)))
    want = [10000 - 1000 * (i + 1) for i in range(5)]
    check("5 concurrent nights with the same account IDs stay separate", [b.get("balance_after") for _, b in res] == want, res)

async def concurrency(c):
    s = sid()
    await post(c, start(s, [("A-1", 10000)], []))
    res = await asyncio.gather(*(post(c, transfer(s, i + 2, 1, 1000)) for i in range(30)))
    approved = sum(1 for _, b in res if b.get("decision") == "APPROVE")
    check("30 concurrent 1000-Taka withdrawals on 10000 -> exactly 10 approved", approved == 10, approved)

async def main():
    limits = httpx.Limits(max_connections=100)
    async with httpx.AsyncClient(base_url=BASE, timeout=20, limits=limits) as c:
        for part in (validation, event_types, ledger, rules, ordering, isolation, concurrency):
            print(f"\n== {part.__name__}")
            try: await part(c)
            except Exception as e: check(f"{part.__name__} ran without error", False, repr(e))
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed; slowest reply {slowest[0]:.2f} s")
    sys.exit(1 if failed else 0)

asyncio.run(main())
