import unicodedata
from collections import defaultdict
from datetime import datetime

from .features import KEYWORDS, fact
from .validation import MONEY_IN, MONEY_OUT

def same(a, b):
    return type(a) is type(b) and a == b

def compare(node, facts, event, state):
    if "all" in node: return all(compare(x, facts, event, state) for x in node["all"])
    if "any" in node: return any(compare(x, facts, event, state) for x in node["any"])
    if "not" in node: return not compare(node["not"], facts, event, state)
    name, op, value = node["fact"], node["op"], node["value"]
    actual = facts[name] if name in facts else fact(name, event, state)
    if op == "is_missing": return actual is None
    if actual is None: return False
    if op == "eq": return same(actual, value)
    if op == "neq": return not same(actual, value) if type(actual) is type(value) else False
    if op in {"gt", "gte", "lt", "lte"}:
        if type(actual) is not int or type(value) is not int: return False
        return {"gt":actual > value,"gte":actual >= value,"lt":actual < value,"lte":actual <= value}[op]
    if op in {"in", "not_in"}:
        if not isinstance(value, list): return False
        hit = any(same(actual, x) for x in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(actual, str) or not isinstance(value, list) or not all(isinstance(x, str) for x in value): return False
        string = unicodedata.normalize("NFC", actual).lower()
        return any(unicodedata.normalize("NFC", x).lower() in string for x in value)
    return False

def leaves(node):
    if "fact" in node: return {node["fact"]}
    if "not" in node: return leaves(node["not"])
    return set().union(*(leaves(x) for x in node.get("all", node.get("any", []))))

def ack():
    return {"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}

class Night:
    def __init__(self, config, rules):
        self.config = config
        self.rules = rules
        self.balances = {a["account_id"]:a["balance"] for a in config["accounts"]}
        self.history = []
        self.responses = {}
        self.payloads = {}
        self.next_seq = 2
        self.pending = {}
        self.gap_task = None
        self.lock = None
        self.frozen = set()
        self.holds = {}
        self.hour_holds = defaultdict(int)
        self.fraud_payees = set()

    def process(self, event):
        typ = event["type"]
        if typ == "RULES_UPDATE":
            self.rules = event["_compiled"]
            result = ack()
        elif typ == "ANALYST_VERDICT":
            self._verdict(event)
            result = ack()
        elif typ in MONEY_IN:
            self.balances[event["account_id"]] += event["amount"]
            result = self._money(event, "APPROVE", ["NONE"], [], [], {})
        elif typ in MONEY_OUT:
            result = self._outgoing(event)
        else:
            result = ack()
        self.history.append({k:v for k,v in event.items() if not k.startswith("_")})
        return result

    def _verdict(self, event):
        prior = self.holds.get(event["ref_seq"])
        original = next((h for h in self.history if h["seq"] == event["ref_seq"]), None)
        if event["verdict"] == "FRAUD" and original and original["type"] == "TRANSFER":
            self.fraud_payees.add(original["counterparty"]["account_id"])
        if prior and not prior["closed"]:
            if event["verdict"] == "FRAUD": self.balances[prior["account_id"]] += prior["amount"]
            elif prior["receiver"]: self.balances[prior["receiver"]] += prior["amount"]
            prior["closed"] = True

    def _money(self, event, decision, reasons, matched, actions, facts):
        result = {"decision":decision,"reason_codes":reasons,"matched_rules":matched,"actions":actions,"balance_after":self.balances[event["account_id"]],"explanation":f"{decision}; reasons: {', '.join(reasons)}."}
        if facts is not None: result["facts"] = facts
        return result

    def _outgoing(self, event):
        account, amount = event["account_id"], event["amount"]
        if account in self.frozen: return self._money(event,"DECLINE",["ACCOUNT_FROZEN"],[],[],None)
        if self.balances[account] < amount: return self._money(event,"DECLINE",["INSUFFICIENT_FUNDS"],[],[],None)
        read = set()
        for rule in self.rules["rules"]: read |= leaves(rule["when"])
        facts = {name:fact(name,event,self) for name in sorted(read) if not name.startswith("event.") and name in KEYWORDS}
        matched = []
        reasons = []
        outcomes = []
        for rule in self.rules["rules"]:
            if compare(rule["when"], facts, event, self):
                matched.append(rule["id"])
                outcomes.append(rule["then"])
                if rule["then"]["reason"] not in reasons: reasons.append(rule["then"]["reason"])
                if rule["stop"]: break
        if outcomes:
            decision = max((x["decision"] for x in outcomes),key={"APPROVE":0,"HOLD":1,"DECLINE":2}.get)
        else:
            decision = self.rules["default"]["decision"]
            reasons = [self.rules["default"]["reason"]]
        # Organiser ruling (10 Dec): with several reason codes, NONE is left out.
        if len(reasons) > 1: reasons = [r for r in reasons if r != "NONE"]
        if not reasons: reasons = ["NONE"]
        hour = datetime.fromisoformat(event["ts"]).strftime("%Y-%m-%dT%H")
        if decision == "HOLD":
            if self.hour_holds[hour] >= self.config["hold_capacity_per_hour"]:
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            else: self.hour_holds[hour] += 1
        actions = []
        if decision == "DECLINE" and any(x["decision"] == "DECLINE" and x["freeze"] for x in outcomes):
            self.frozen.add(account); actions = [{"type":"FREEZE","account_id":account}]
        receiver = event["counterparty"]["account_id"] if event["type"] == "TRANSFER" and event["rail"] == "INTERNAL" else None
        if decision in {"APPROVE", "HOLD"}:
            self.balances[account] -= amount
            if decision == "APPROVE" and receiver: self.balances[receiver] += amount
            if decision == "HOLD": self.holds[event["seq"]] = {"account_id":account,"amount":amount,"receiver":receiver,"closed":False}
        result = self._money(event,decision,reasons,matched,actions,facts)
        result["explanation"] = f"{decision} by {', '.join(matched) if matched else 'default'} ({', '.join(reasons)}); facts: " + ", ".join(f"{k}={str(v).lower() if isinstance(v,bool) else v}" for k,v in facts.items()) + "."
        return result
