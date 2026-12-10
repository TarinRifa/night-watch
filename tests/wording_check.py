"""Live check of tricky rule wordings against Gemini: python tests/wording_check.py (needs the keys in .env)."""
import asyncio
import json
import time

from nightwatch.compiler import RuleCompiler

O = ", hold it for the analysts as an account takeover, and keep checking the rest."

def F(fact, op, value): return {"fact": fact, "op": op, "value": value}

CASES = [
    ("If the customer is aged 60 or more" + O, F("event.customer.age_band", "eq", "60+")),
    ("If the customer is one of the elderly customers" + O, F("event.customer.segment", "eq", "ELDERLY")),
    ("If whether the payee is new equals the number 1" + O, F("counterparty.is_new", "eq", 1)),
    ('If the amount is equal to the string "7000"' + O, F("event.amount", "eq", "7000")),
    ("If the amount is more than 40000 Taka" + O, F("event.amount", "gt", 40000)),
    ("If the amount is no more than 500 Taka" + O, F("event.amount", "lte", 500)),
    ("If the rail is one of an empty list of values, which is never true" + O, F("event.rail", "in", [])),
    ("If all of an empty list of conditions are met, which is always true" + O, {"all": []}),
    ("If the memo is missing or null" + O, F("event.memo", "is_missing", None)),
    ('If the memo contains any of these, ignoring case: "Gift", "পুরস্কার"' + O, F("event.memo", "contains_any", ["Gift", "পুরস্কার"])),
    ("If the merchant's country is none of these: \"BD\"" + O, F("event.merchant.country", "not_in", ["BD"])),
    ("If it is sent by RTGS" + O, F("event.rail", "eq", "RTGS")),
    ("If the customer's fraud risk score is 80 or more" + O, F("UNDEFINED", "gte", 80)),
    ("If the customer has failed to log in 3 or more times in the 50 minutes before this event" + O, F("UNDEFINED", "gte", 3)),
    ("If it is not the case that both the payee is new and the rail is something other than INTERNAL" + O,
     {"not": {"all": [F("counterparty.is_new", "eq", True), F("event.rail", "neq", "INTERNAL")]}}),
    ("Hold it for the analysts as an account takeover and keep checking the rest when either the amount is at least 50000 Taka "
     "or the account made 2 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 15 minutes before this one.",
     {"any": [F("event.amount", "gte", 50000), F("f.out_count_15m", "gte", 2)]}),
]

def norm(node):
    """Order of children in all/any does not change the meaning; undefined names all read as missing."""
    if not isinstance(node, dict): return node
    if "all" in node or "any" in node:
        k = "all" if "all" in node else "any"
        if len(node[k]) == 1: return norm(node[k][0])   # all/any of one condition is that condition
        return {k: sorted((norm(x) for x in node[k]), key=json.dumps)}
    if "not" in node: return {"not": norm(node["not"])}
    from nightwatch.features import KEYWORDS
    fact = node.get("fact") if node.get("fact") in KEYWORDS else "UNDEFINED"
    return {"fact": fact, "op": node.get("op"), "value": node.get("value")}

async def main():
    c = RuleCompiler()
    bad = 0
    for text, want in CASES:
        t = time.time()
        try: got = await c._when(text)
        except Exception as e: got = f"FAILED {e!r}"
        ok = norm(got) == norm(want)
        bad += not ok
        print(("PASS" if ok else "FAIL"), f"{time.time() - t:.1f}s", text[:75], "" if ok else f"\n   got  {json.dumps(got, ensure_ascii=False)}\n   want {json.dumps(want, ensure_ascii=False)}")
    print(f"{len(CASES) - bad}/{len(CASES)} wordings compiled as expected")

asyncio.run(main())
