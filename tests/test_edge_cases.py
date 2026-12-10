"""Edge cases from the team's checklist, checked against the spec (Problem Statement 10, Rule Language 1)."""
import asyncio

from nightwatch import compiler as comp
from nightwatch.engine import compare
from tests.test_mechanics import event, night, transfer

def rule(rid, when, decision="DECLINE", freeze=False, stop=False, reason="ACCOUNT_TAKEOVER"):
    return {"id":rid,"when":when,"then":{"decision":decision,"reason":reason,"freeze":freeze},"stop":stop}

AMOUNT_GTE_50 = {"fact":"event.amount","op":"gte","value":50}

def test_balance_edges():
    s = night("APPROVE")
    assert s.process(transfer(2, 101))["reason_codes"] == ["INSUFFICIENT_FUNDS"]   # one taka over
    r = s.process(transfer(3, 100))                                                # exactly the balance
    assert r["decision"] == "APPROVE" and r["balance_after"] == 0 and s.balances["A-2"] == 100

def test_holds_reserve_and_never_double_reserve():
    s = night("HOLD", capacity=5)
    assert s.process(transfer(2, 60))["balance_after"] == 40
    assert s.process(transfer(3, 60))["reason_codes"] == ["INSUFFICIENT_FUNDS"]    # same funds twice
    assert s.process(event(4,"SALARY_CREDIT",account_id="A-1",amount=30))["balance_after"] == 70   # credit during hold
    assert s.process(transfer(5, 70))["decision"] == "HOLD"
    s.process(event(6,"ANALYST_VERDICT",ref_seq=2,verdict="FRAUD"))                 # release one
    assert s.balances["A-1"] == 60
    s.process(event(7,"ANALYST_VERDICT",ref_seq=2,verdict="LEGIT"))                 # second verdict: no effect
    s.process(event(8,"ANALYST_VERDICT",ref_seq=5,verdict="LEGIT"))
    s.process(event(9,"ANALYST_VERDICT",ref_seq=5,verdict="LEGIT"))
    assert s.balances == {"A-1":60,"A-2":70}
    s.process(event(10,"ANALYST_VERDICT",ref_seq=4,verdict="FRAUD"))                # not a hold: no effect
    s.process(event(11,"ANALYST_VERDICT",ref_seq=99,verdict="FRAUD"))               # future seq: no effect
    assert s.balances == {"A-1":60,"A-2":70}

def test_hold_capacity_boundary_counts_only_final_holds_per_dhaka_hour():
    s = night("HOLD", capacity=2)
    assert [s.process(transfer(n, 10))["decision"] for n in (2, 3, 4)] == ["HOLD", "HOLD", "APPROVE"]
    s.process(event(5,"ANALYST_VERDICT",ref_seq=2,verdict="FRAUD"))                 # resolving gives nothing back
    assert s.process(transfer(6, 10))["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    late = transfer(70, 10)                                                         # 23:10, the next hour
    assert s.process(late)["decision"] == "HOLD"

def test_freeze_needs_final_decline_and_internal_receiver_still_credited():
    s = night("APPROVE")
    s.rules["rules"] = [rule("hold-it", AMOUNT_GTE_50, "HOLD", stop=True), rule("dec", AMOUNT_GTE_50, freeze=True)]
    r = s.process(transfer(2, 60))
    assert r["decision"] == "HOLD" and r["actions"] == [] and "A-1" not in s.frozen   # stop before the freeze rule
    s.rules["rules"] = [rule("dec", AMOUNT_GTE_50, freeze=True)]
    s.process(event(3,"SALARY_CREDIT",account_id="A-1",amount=100))
    assert s.process(transfer(4, 50))["actions"] == [{"type":"FREEZE","account_id":"A-1"}]
    s.frozen.add("A-2")
    s.rules["rules"] = []
    s.process(event(5,"SALARY_CREDIT",account_id="A-2",amount=5))                   # credit into frozen account
    s.frozen.discard("A-1")
    s.process(transfer(6, 10))                                                      # INTERNAL into frozen A-2
    assert s.balances["A-2"] == 15

def test_threshold_and_rule_combining():
    s = night("APPROVE")
    s.rules["rules"] = [rule("approve", AMOUNT_GTE_50, "APPROVE", reason="NONE"), rule("decline", AMOUNT_GTE_50, reason="MULE_ACTIVITY")]
    r = s.process(transfer(2, 50))                                                  # exactly at the threshold
    assert r["decision"] == "DECLINE" and r["matched_rules"] == ["approve", "decline"]
    assert r["reason_codes"] == ["MULE_ACTIVITY"]                                   # NONE dropped beside other codes
    below = s.process(transfer(3, 49))
    assert below["decision"] == "APPROVE" and below["matched_rules"] == []

def test_empty_and_nested_conditions():
    s, e = night(), transfer(2)
    assert compare({"all": []}, {}, e, s) is True
    assert compare({"any": []}, {}, e, s) is False
    assert compare({"not": {"any": []}}, {}, e, s) is True
    deep = {"all":[{"any":[{"not":{"all":[{"fact":"event.rail","op":"neq","value":"INTERNAL"}]}}]}]}
    assert compare(deep, {}, e, s) is True
    assert compare({"fact":"event.amount","op":"in","value":[]}, {}, e, s) is False
    assert compare({"fact":"event.amount","op":"not_in","value":[]}, {}, e, s) is True
    assert compare({"fact":"event.memo","op":"not_in","value":["x"]}, {}, e, s) is False   # missing fact

def test_fraud_payee_and_facts_content():
    s = night("APPROVE")
    s.process(transfer(2, 10))
    s.process(event(3,"ANALYST_VERDICT",ref_seq=2,verdict="FRAUD"))                 # approved transfer, still marks payee
    s.rules["rules"] = [rule("cf", {"fact":"counterparty.confirmed_fraud","op":"eq","value":True}),
                        rule("off", {"fact":"event.amount","op":"gte","value":1}, "APPROVE", reason="NONE")]
    r = s.process(transfer(4, 10))
    assert r["decision"] == "DECLINE" and r["facts"] == {"counterparty.confirmed_fraud": True}   # no event.* echoed

def test_priority_ties_negative_large_disabled_and_empty_rulesets():
    async def run():
        c = comp.RuleCompiler()
        async def when(text): return {"all": []}
        c._when = when
        text = lambda d: f"If anything, {d} it as an account takeover, and keep checking the rest."
        rs = {"version":"v","default":{"decision":"HOLD","reason":"NONE"},"rules":[
            {"id":"B","priority":5,"enabled":True,"text":text("decline")},
            {"id":"A","priority":5,"enabled":True,"text":text("approve")},
            {"id":"Z","priority":-3,"enabled":True,"text":text("approve")},
            {"id":"Y","priority":10**12,"enabled":True,"text":text("approve")},
            {"id":"top","priority":-10**9,"enabled":False,"text":text("decline")}]}
        out = await c.compile(rs)
        assert [r["id"] for r in out["rules"]] == ["Z", "A", "B", "Y"]
        assert out == await c.compile(rs)                                           # same ruleset twice
        empty = await c.compile({"version":"v2","default":{"decision":"HOLD","reason":"NONE"},"rules":[]})
        s = night("APPROVE", capacity=5); s.rules = empty
        assert s.process(transfer(2, 10))["decision"] == "HOLD"                     # no rules -> default
    asyncio.run(run())
