import asyncio
import time

from nightwatch import compiler as comp

WHEN = {"fact": "event.amount", "op": "gte", "value": 10000}
A = "If the amount is 10000 Taka or more, hold it for the analysts as a social engineering scam, and keep checking the rest."
B = "If the amount is 20000 Taka or more, decline it as mule activity, and keep checking the rest."

def ruleset(*texts):
    return {"version": "R", "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": f"R-{i}", "priority": i, "enabled": True, "text": t} for i, t in enumerate(texts)]}

def fake(c, script):
    """Replace the Gemini call: script(text, call_number) -> awaitable answer."""
    calls = []
    c.used_keys = []
    async def gemini(text, timeout=7.0, key=0):
        calls.append(text); c.used_keys.append(key % len(c.keys))
        return await asyncio.wait_for(script(text, len(calls)), timeout)
    c.keys = ["key-1", "key-2"]; c._gemini = gemini
    return calls

def test_rule_text_compiled_once_across_rulesets_and_concurrent_nights():
    async def run():
        c = comp.RuleCompiler()
        async def answer(text, n):
            await asyncio.sleep(0.05); return {"when": WHEN}
        calls = fake(c, answer)
        await asyncio.gather(c.compile(ruleset(A)), c.compile(ruleset(A, B)))
        await c.compile(ruleset(B, A))
        assert sorted(calls) == sorted([A, B]), calls
    asyncio.run(run())

def test_slow_call_gets_a_backup_request():
    async def run():
        comp.HEDGE_AFTER = 0.1
        c = comp.RuleCompiler()
        async def answer(text, n):
            await asyncio.sleep(5 if n == 1 else 0.05); return {"when": WHEN}
        calls = fake(c, answer)
        t = time.time()
        result = await c.compile(ruleset(A))
        assert time.time() - t < 1 and len(calls) == 2 and result["rules"][0]["when"] == WHEN
        assert c.used_keys == [0, 1], c.used_keys  # the backup goes to the second key's quota
    try: asyncio.run(run())
    finally: comp.HEDGE_AFTER = 2.0

def test_failed_call_is_retried_and_failures_are_not_cached():
    async def run():
        c = comp.RuleCompiler()
        async def answer(text, n):
            if n == 1: raise comp.CompilationFailed()
            return {"when": WHEN}
        calls = fake(c, answer)
        assert (await c.compile(ruleset(A)))["rules"][0]["then"]["decision"] == "HOLD"
        assert len(calls) == 2 and c.used_keys == [0, 1], c.used_keys  # the retry uses the other key
    asyncio.run(run())

def test_keep_warm_calls_gemini_repeatedly():
    async def run():
        comp.WARM_EVERY = 0.05
        c = comp.RuleCompiler()
        async def answer(text, n): return {"when": WHEN}
        calls = fake(c, answer)
        task = asyncio.create_task(c.keep_warm())
        await asyncio.sleep(0.18); task.cancel()
        assert len(calls) >= 4 and set(c.used_keys) == {0, 1}  # both keys stay warm
    try: asyncio.run(run())
    finally: comp.WARM_EVERY = 240

def test_hung_calls_get_more_attempts_up_to_the_limit():
    async def run():
        comp.HEDGE_AFTER = 0.05
        c = comp.RuleCompiler()
        async def answer(text, n):
            await asyncio.sleep(10 if n < 3 else 0.02); return {"when": WHEN}   # first two hang
        calls = fake(c, answer)
        t = time.time()
        assert (await c.compile(ruleset(A)))["rules"][0]["when"] == WHEN
        assert time.time() - t < 1 and len(calls) == 3 and c.used_keys == [0, 1, 0]
        async def never(text, n):
            await asyncio.sleep(10)
        c2 = comp.RuleCompiler(); calls2 = fake(c2, never)
        try: await c2._hedged(A, 0.5); assert False
        except comp.CompilationFailed: pass
        assert len(calls2) <= comp.MAX_ATTEMPTS
    try: asyncio.run(run())
    finally: comp.HEDGE_AFTER = 2.0
