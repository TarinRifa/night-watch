import copy
from datetime import datetime, timedelta, timezone

from nightwatch.engine import Night, compare
from nightwatch.features import fact
from nightwatch.validation import BadEvent, validate

BASE = datetime(2026, 12, 10, 22, 0, tzinfo=timezone(timedelta(hours=6)))

def event(seq, typ, **fields):
    stamp = (BASE + timedelta(minutes=seq)).isoformat(timespec="seconds")
    return {"session_id":"test","seq":seq,"ts":stamp,"received_at":stamp,"type":typ,**fields}

def night(decision="HOLD", capacity=1):
    rules = {"default":{"decision":decision,"reason":"NONE"},"rules":[]}
    config = {"hold_capacity_per_hour":capacity,"accounts":[{"account_id":"A-1","customer_id":"C-1","balance":100},{"account_id":"A-2","customer_id":"C-2","balance":0}]}
    return Night(config,rules)

def transfer(seq, amount=30):
    return event(seq,"TRANSFER",account_id="A-1",amount=amount,rail="INTERNAL",counterparty={"account_id":"A-2","bank":"Byte City","name":"Other","first_seen":None},customer={"id":"C-1","segment":"GENERAL","age_band":"26-35","avg_monthly_out":50,"home_geo":"Dhaka","account_age_days":100,"last_active_days":1},geo="Dhaka",device_id="D")

def test_hold_capacity_and_verdict():
    state = night()
    first = state.process(transfer(2))
    assert first["decision"] == "HOLD" and first["balance_after"] == 70
    assert state.balances["A-2"] == 0
    second = state.process(transfer(3))
    assert second["decision"] == "APPROVE" and second["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    assert state.balances == {"A-1":40,"A-2":30}
    state.process(event(4,"ANALYST_VERDICT",ref_seq=2,verdict="LEGIT"))
    assert state.balances == {"A-1":40,"A-2":60}
    state.process(event(5,"ANALYST_VERDICT",ref_seq=2,verdict="FRAUD"))
    assert state.balances == {"A-1":40,"A-2":60}
    state.process(event(6,"ANALYST_VERDICT",ref_seq=3,verdict="FRAUD"))
    assert "A-2" in state.fraud_payees

def test_freeze_and_credit():
    state = night("APPROVE")
    state.rules["rules"] = [{"id":"freeze","when":{"fact":"event.amount","op":"gte","value":20},"then":{"decision":"DECLINE","reason":"ACCOUNT_TAKEOVER","freeze":True},"stop":True}]
    first = state.process(transfer(2))
    assert first["actions"] == [{"type":"FREEZE","account_id":"A-1"}]
    assert state.process(transfer(3))["reason_codes"] == ["ACCOUNT_FROZEN"]
    state.process(event(4,"SALARY_CREDIT",account_id="A-1",amount=50))
    assert state.balances["A-1"] == 150

def test_features_and_strict_comparison():
    state = night("APPROVE")
    state.process(event(2,"LOGIN",customer={"id":"C-1"},device_id="D",success=False))
    state.process(event(3,"SIM_SWAP",customer={"id":"C-1"}))
    current = transfer(4)
    assert fact("f.failed_logins_45m",current,state) == 1
    assert fact("f.mins_since_sim_swap",current,state) == 1
    assert fact("counterparty.is_new",current,state) is True
    assert fact("txn.amount_pct_of_monthly_avg",current,state) == 60
    assert compare({"fact":"counterparty.is_new","op":"eq","value":1},{},current,state) is False
    assert compare({"fact":"does.not.exist","op":"neq","value":1},{},current,state) is False

def test_invalid_does_not_advance():
    state = night()
    state.config["night_start"] = BASE.isoformat(timespec="seconds")
    state.config["night_end"] = (BASE+timedelta(hours=5)).isoformat(timespec="seconds")
    state.config["gap_timeout_ms"] = 1500
    state.config["rules"] = {"default":{"decision":"APPROVE","reason":"NONE"},"rules":[],"version":"R"}
    bad = transfer(2,0)
    try: validate(bad,{"test":state})
    except BadEvent as exc: assert exc.code == "INVALID_FIELD"
    else: assert False
    assert state.next_seq == 2

def test_crash_in_one_event_does_not_stall_the_night():
    import asyncio, httpx
    from nightwatch import engine
    from nightwatch.app import app, sessions
    DATA = __import__("json").loads((__import__("pathlib").Path(__file__).parent / "night0.json").read_text(encoding="utf-8"))
    original = engine.Night.process
    def boom(self, event):
        if event["seq"] == 2: raise RuntimeError("forced")
        return original(self, event)
    async def run():
        sessions.clear(); engine.Night.process = boom
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                for d in DATA["deliveries"][:3]:
                    r = await client.post("/decide", json=d["event"])
                    assert r.status_code == 200, r.text
        finally:
            engine.Night.process = original
    asyncio.run(run())

def test_idle_nights_are_removed_and_busy_ones_kept():
    import asyncio, httpx
    from nightwatch import app as appmod
    DATA = __import__("json").loads((__import__("pathlib").Path(__file__).parent / "night0.json").read_text(encoding="utf-8"))
    async def run():
        appmod.sessions.clear()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=appmod.app), base_url="http://test") as client:
            first = DATA["deliveries"][0]["event"]
            other = {**first, "session_id": "S-other"}
            assert (await client.post("/decide", json=first)).status_code == 200
            assert (await client.post("/decide", json=other)).status_code == 200
            appmod.sessions[first["session_id"]].last_seen -= appmod.IDLE_SECONDS + 1
            appmod.last_sweep[0] = 0
            assert (await client.post("/decide", json={**DATA["deliveries"][1]["event"], "session_id": "S-other"})).status_code == 200
            assert first["session_id"] not in appmod.sessions and "S-other" in appmod.sessions
    asyncio.run(run())

def _night0():
    return __import__("json").loads((__import__("pathlib").Path(__file__).parent / "night0.json").read_text(encoding="utf-8"))

def test_nan_and_infinity_are_malformed_json():
    import asyncio, httpx, json
    from nightwatch.app import app, sessions
    async def run():
        sessions.clear()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            for token in ("NaN", "Infinity", "-Infinity"):
                r = await client.post("/decide", content='{"session_id":"S","seq":' + token + '}')
                assert (r.status_code, r.json()) == (400, {"error": "MALFORMED_JSON"}), token
    asyncio.run(run())

def test_gap_timer_restarts_when_the_night_moves_forward():
    import asyncio, copy, httpx
    from nightwatch.app import app, sessions
    data = _night0()
    async def run():
        sessions.clear()
        start = copy.deepcopy(data["deliveries"][0]["event"]); start["config"]["gap_timeout_ms"] = 300
        login = data["deliveries"][1]["event"]
        ev = lambda seq, m: {**login, "seq": seq, "ts": f"2026-12-10T22:4{m}:00+06:00"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            await client.post("/decide", json=start)
            t3 = asyncio.create_task(client.post("/decide", json=ev(3, 1)))   # waits for 2
            t5 = asyncio.create_task(client.post("/decide", json=ev(5, 3)))   # waits for 4
            await asyncio.sleep(0.2)
            assert (await client.post("/decide", json=ev(2, 0))).status_code == 200   # night moves to 4
            await asyncio.sleep(0.2)   # 0.4 s since 5 arrived, but only 0.2 s waiting for 4
            r4 = await client.post("/decide", json=ev(4, 2))
            assert r4.status_code == 200, r4.text   # 4 not given up early
            assert (await t3).status_code == 200 and (await t5).status_code == 200
    asyncio.run(run())

def test_dropped_request_still_finishes_its_event():
    import asyncio, copy, httpx
    from nightwatch import app as appmod
    data = _night0()
    async def run():
        appmod.sessions.clear()
        original = appmod._apply
        async def slow(night, event):
            await asyncio.sleep(0.2); return await original(night, event)
        appmod._apply = slow
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=appmod.app), base_url="http://test") as client:
                await client.post("/decide", json=data["deliveries"][0]["event"])
                login = data["deliveries"][1]["event"]
                task = asyncio.create_task(client.post("/decide", json=login))
                await asyncio.sleep(0.05); task.cancel()   # the caller hangs up mid-processing
                await asyncio.sleep(0.3)
                night = appmod.sessions[login["session_id"]]
                assert night.next_seq == 3 and 2 in night.responses
                r = await client.post("/decide", json=login)   # its retry gets the stored answer
                assert r.status_code == 200 and r.json()["decision"] == "ACK"
        finally:
            appmod._apply = original
    asyncio.run(run())

def test_unexpected_error_still_answers_json():
    import asyncio, httpx
    from nightwatch import app as appmod
    async def run():
        original = appmod.validate
        def broken(event, sessions): raise RuntimeError("boom")
        appmod.validate = broken
        try:
            transport = httpx.ASGITransport(app=appmod.app, raise_app_exceptions=False)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r = await client.post("/decide", json={"x": 1})
                assert r.status_code == 500 and r.json() == {"error": "INTERNAL_ERROR"}
        finally:
            appmod.validate = original
    asyncio.run(run())
