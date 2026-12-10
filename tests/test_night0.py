import asyncio
import copy
import json
from pathlib import Path

import httpx

from nightwatch.app import app, sessions

DATA = json.loads((Path(__file__).parent / "night0.json").read_text(encoding="utf-8"))

def test_official_night0():
    async def run():
        sessions.clear()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/health")).json() == {"status":"ok"}
            for delivery in DATA["deliveries"]:
                if delivery["wave"] == "ooo" and delivery["event"]["seq"] == 3:
                    continue
                if delivery["wave"] == "ooo" and delivery["event"]["seq"] == 4:
                    d3 = next(x for x in DATA["deliveries"] if x["event"]["seq"] == 3)
                    fourth = asyncio.create_task(client.post("/decide", json=delivery["event"]))
                    await asyncio.sleep(.03)
                    third = await client.post("/decide", json=d3["event"])
                    fourth = await fourth
                    assert third.status_code == d3["status"]
                    assert fourth.status_code == delivery["status"]
                    for key, value in d3["body"].items():
                        if key != "explanation": assert third.json().get(key) == value
                    for key, value in delivery["body"].items():
                        if key != "explanation": assert fourth.json().get(key) == value
                    continue
                response = await client.post("/decide", json=delivery["event"])
                expected = delivery["body"]
                assert response.status_code == delivery["status"], (delivery["event"]["seq"],response.text)
                for key, value in expected.items():
                    if key != "explanation": assert response.json().get(key) == value, (delivery["event"]["seq"],key,response.json())
            event = DATA["deliveries"][5]["event"]
            duplicate = await client.post("/decide",json=event)
            assert duplicate.json()["decision"] == "HOLD"
            retried = copy.deepcopy(event); retried["received_at"] = "2026-12-10T23:25:00+06:00"
            again = await client.post("/decide",json=retried)
            assert again.status_code == 200 and again.json() == duplicate.json()
            mismatch = copy.deepcopy(event); mismatch["amount"] = 1
            assert (await client.post("/decide",json=mismatch)).json() == {"error":"PAYLOAD_MISMATCH"}
    asyncio.run(run())

def test_gap_and_stale():
    async def run():
        sessions.clear()
        start = copy.deepcopy(DATA["deliveries"][0]["event"])
        start["config"]["gap_timeout_ms"] = 20
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as client:
            assert (await client.post("/decide",json=start)).status_code == 200
            later = copy.deepcopy(DATA["deliveries"][2]["event"])
            response = await client.post("/decide",json=later)
            assert response.status_code == 200
            earlier = copy.deepcopy(DATA["deliveries"][1]["event"])
            assert (await client.post("/decide",json=earlier)).json() == {"error":"STALE_SEQ"}
    asyncio.run(run())
