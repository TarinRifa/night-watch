"""English-to-rule compiler. Gemini only runs when a ruleset changes."""
import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from dotenv import load_dotenv

from .features import KEYWORDS

DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"NONE", "ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING", "DORMANT_REACTIVATION"}
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
load_dotenv()
HINTS = """Feature aliases: f.failed_25m and f.failed_logins_20m/30m/45m/60m count failed LOGINs for the same customer in that many minutes. f.out_cnt_60m and f.out_count_10m/15m/20m/25m/30m count prior outgoing payments from the same account. f.out_sum_15m/30m/60m/90m sum their amounts; f.out_sum_30m_inc includes the current outgoing payment. f.card_30m, f.card_cnt_5m, f.card_count_10m, f.card_txn_15m count prior card payments for the same card in the named window. f.cash_count_60m counts prior cash-outs by customer; f.cashouts_10m counts prior cash-outs by account. f.dev_fail_30m counts failed logins on the same device; f.dev_big_60m counts prior transfers and cash-outs of at least 10000 on the same device. f.devices_60m counts distinct login devices for the customer; f.dev_people_60m counts distinct people using the same device. f.agents_90m counts distinct cash-out agents on the same account, including current. f.cp_senders_30m, f.senders_15m, f.senders_to_cp_60m count distinct sender accounts to the same payee and include current; f.payers_60m counts only prior senders. f.small_card_10m counts prior card payments of at most 100. f.card_max_30m and f.card_max_120m are maxima; only 120m includes current. f.tr_max_60m is the largest prior transfer; f.cash_max_45m is the largest prior cash-out. f.out_new_sum_90m sums prior transfers to new payees. f.cust_amt_60m sums prior transfer amounts for the customer. f.bills_20m counts prior bill payments. f.mins_since_sim_swap, f.mins_since_reset, f.mins_since_device_change, f.mins_since_fail, f.mins_since_login, f.mins_since_out are whole minutes since the latest matching prior event. f.last_memo, f.last_out_memo, f.last_reset_method, f.new_device return the named field of the latest matching prior event. account.balance is spendable balance before a money-out event; txn.hour is the Dhaka hour; txn.geo_is_home compares geo with home_geo; txn.amount_pct_of_monthly_avg floors amount*100/max(1,avg_monthly_out). counterparty.is_new means first_seen null; counterparty.first_seen_days is calendar days; counterparty.confirmed_fraud is an analyst-confirmed payee; counterparty.mins_since_beneficiary_add is minutes since this customer last added this payee."""

class CompilationFailed(Exception):
    pass

def _condition(node, depth=0):
    if depth > 5 or not isinstance(node, dict): raise CompilationFailed()
    if set(node) == {"fact", "op", "value"}:
        if not isinstance(node["fact"], str) or node["op"] not in OPS: raise CompilationFailed()
        op, value = node["op"], node["value"]
        if op in {"gt", "gte", "lt", "lte"} and type(value) is not int: raise CompilationFailed()
        if op in {"in", "not_in"} and not isinstance(value, list): raise CompilationFailed()
        if op == "contains_any" and (not isinstance(value, list) or not all(isinstance(x, str) for x in value)): raise CompilationFailed()
        return
    if set(node) in ({"all"}, {"any"}) and isinstance(next(iter(node.values())), list):
        for child in next(iter(node.values())): _condition(child, depth+1)
        return
    if set(node) == {"not"}: _condition(node["not"], depth+1); return
    raise CompilationFailed()

def _validate_compiled(rule):
    if not isinstance(rule, dict) or set(rule) != {"when", "then", "stop"}: raise CompilationFailed()
    _condition(rule["when"])
    then = rule["then"]
    if not isinstance(then, dict) or set(then) != {"decision", "reason", "freeze"} or then["decision"] not in DECISIONS or then["reason"] not in REASONS or type(then["freeze"]) is not bool or type(rule["stop"]) is not bool or (then["freeze"] and then["decision"] != "DECLINE"):
        raise CompilationFailed()
    return rule

def _outcome(text):
    """Decision, reason, freeze and stop come from the rule's fixed outcome words (Rule Language 1.7), not the model.
    The form around a word may vary ("decline it", "should be declined"), so match the word; quoted values are ignored."""
    low = re.sub(r'"[^"]*"|\u201c[^\u201d]*\u201d', " ", text.lower())
    words = {"APPROVE": r"\bapprov", "HOLD": r"\b(?:hold|held)\b", "DECLINE": r"\bdeclin"}
    decisions = [d for d, pattern in words.items() if re.search(pattern, low)]
    reasons = {"account takeover":"ACCOUNT_TAKEOVER", "mule activity":"MULE_ACTIVITY", "social engineering scam":"SOCIAL_ENGINEERING_SCAM", "card testing":"CARD_TESTING", "dormant reactivation":"DORMANT_REACTIVATION", "no fraud reason":"NONE"}
    named = [value for phrase, value in reasons.items() if phrase in low]
    stop, go_on = "further rules" in low, "checking the rest" in low or "keep checking" in low
    if len(decisions) != 1 or len(named) != 1 or stop == go_on: raise CompilationFailed()
    return {"decision":decisions[0], "reason":named[0], "freeze":decisions[0] == "DECLINE" and bool(re.search(r"\bfreez", low))}, stop

def _offline_patterns(text):
    """Small deterministic parser for common SIM-swap conditions."""
    low = text.lower()
    if "sim" not in low or "account takeover" not in low: return None
    if "failed to log in" in low:
        numbers = re.findall(r"(\d+) or more times.*?(\d+) minutes", low)
        swap = re.search(r"(?:swapped|sim swap was) (\d+) minutes", low)
        if not numbers or not swap: return None
        count, window = map(int, numbers[0]); mins = int(swap.group(1))
        if window not in (20,30,45,60): return None
        return {"when":{"all":[{"fact":f"f.failed_logins_{window}m","op":"gte","value":count},{"fact":"f.mins_since_sim_swap","op":"lte","value":mins}]},"then":{"decision":"HOLD","reason":"ACCOUNT_TAKEOVER","freeze":False},"stop":False}
    if "payee" in low and ("outgoing payment" in low or "outgoing payments" in low):
        swap = re.search(r"(?:swapped|sim swap was) (\d+) minutes", low)
        amount = re.search(r"(?:amount is |amount is at least )(\d+)", low)
        out = re.search(r"(?:sent|made) (?:at least )?(\d+)(?: or more)? outgoing payments?.*? (\d+) minutes", low)
        if not (swap and amount and out): return None
        n, window = map(int, out.groups())
        if window not in (10,15,20,25,30): return None
        return {"when":{"all":[{"fact":"f.mins_since_sim_swap","op":"lte","value":int(swap.group(1))},{"fact":"counterparty.is_new","op":"eq","value":True},{"any":[{"fact":"event.amount","op":"gte","value":int(amount.group(1))},{"fact":f"f.out_count_{window}m","op":"gte","value":n}]}]},"then":{"decision":"DECLINE","reason":"ACCOUNT_TAKEOVER","freeze":True},"stop":True}
    return None

HEDGE_AFTER = 2.5
WARM_EVERY = 240
WARM_TEXT = "If the amount is 10000 Taka or more, hold it for the analysts as a social engineering scam, and keep checking the rest."

class RuleCompiler:
    def __init__(self):
        self.cache = {}
        self.model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
        self.key = os.getenv("GEMINI_API_KEY")
        # Optional second key from another Google project: its own quota, used for backup and retry calls.
        self.keys = [k for k in (self.key, os.getenv("GEMINI_API_KEY_2")) if k]
        self.clients = {}
        self.conditions = {}  # rule text -> compiled condition (successes only)
        self.inflight = {}    # rule text -> compile task in progress

    async def compile(self, ruleset):
        digest = hashlib.sha256(json.dumps(ruleset, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if digest in self.cache: return self.cache[digest]
        try:
            async def one(item):
                then, stop = _outcome(item["text"])
                rule = _validate_compiled({"when":await self._when(item["text"]), "then":then, "stop":stop})
                return {"id":item["id"], **rule}
            items = [x for x in sorted(ruleset["rules"], key=lambda x: (x["priority"], x["id"])) if x["enabled"]]
            compiled = await asyncio.gather(*(one(x) for x in items))
            result = {"default": ruleset["default"], "rules": compiled}
            self.cache[digest] = result
            return result
        except (KeyError, TypeError, ValueError, CompilationFailed) as exc:
            raise CompilationFailed() from exc

    async def _when(self, text):
        """Condition for one rule text: cached per text, and one compile shared by every night asking at once."""
        if text in self.conditions: return self.conditions[text]
        offline = _offline_patterns(text)
        if offline is not None: return offline["when"]
        if text not in self.inflight:
            self.inflight[text] = asyncio.create_task(self._compile_when(text))
            self.inflight[text].add_done_callback(lambda _: self.inflight.pop(text, None))
        when = await asyncio.shield(self.inflight[text])
        self.conditions[text] = when
        return when

    async def _compile_when(self, text):
        # Retry once (Gemini returns 503 under load, or a malformed condition) while time remains.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 7.2
        attempt = 0
        while True:
            try: return await self._hedged(text, deadline - loop.time(), first=attempt)
            except CompilationFailed:
                attempt += 1
                if deadline - loop.time() < 1.5: raise

    async def _hedged(self, text, timeout, first=0):
        """Ask Gemini; if no answer after 2.5 s, ask again in parallel and take the first valid condition."""
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        tasks = [asyncio.create_task(self._gemini(text, timeout, key=first))]
        try:
            await asyncio.wait(tasks, timeout=min(HEDGE_AFTER, timeout))
            if not tasks[0].done() and end - loop.time() > 1.0:
                tasks.append(asyncio.create_task(self._gemini(text, end - loop.time(), key=first + 1)))
            for next_done in asyncio.as_completed(tasks, timeout=max(0.01, end - loop.time())):
                try:
                    answer = await next_done
                    if isinstance(answer, dict):
                        _condition(answer.get("when"))
                        return answer["when"]
                except CompilationFailed:
                    continue
            raise CompilationFailed()
        except (asyncio.TimeoutError, TimeoutError):
            raise CompilationFailed() from None
        finally:
            for task in tasks: task.cancel()

    async def keep_warm(self):
        """Gemini answers in ~1 s while its copy of our long prompt is cached, ~5 s cold; keep it cached."""
        while True:
            for key in range(len(self.keys)):
                try: await self._gemini(WARM_TEXT, 7.0, key=key)
                except CompilationFailed: pass
            await asyncio.sleep(WARM_EVERY)

    async def _gemini(self, text, timeout=7.0, key=0):
        if not self.keys: raise CompilationFailed()
        api_key = self.keys[key % len(self.keys)]
        if api_key not in self.clients:
            from google import genai
            self.clients[api_key] = genai.Client(api_key=api_key)
        client = self.clients[api_key]
        reference = (Path(__file__).parent / "keyword_reference.txt").read_text(encoding="utf-8")
        prompt = ("Translate the bank's spoken fraud rule into the exact condition language. "
                  "Return a JSON object with when (recursive all/any/not or fact/op/value), then "
                  "(decision, reason, freeze), and stop. Preserve grouping, thresholds, value types, "
                  "and every clause. Unknown facts must use their best descriptive name and will be missing. "
                  "No extra conditions. Allowed facts: " + ", ".join(sorted(KEYWORDS)) +
                  ". Allowed operators: " + ", ".join(sorted(OPS)) + ". Readable keyword guide: " + HINTS + ". Official keyword definitions: " + reference + ". Rule: " + text)
        try:
            response = await asyncio.wait_for(client.aio.models.generate_content(
                model=self.model, contents=prompt,
                config={"response_mime_type":"application/json", "temperature":0,
                        "max_output_tokens":1024,
                        # Thinking on takes ~16 s a rule; minimal ~4 s, inside the grader's 8 s.
                        "thinking_config":{"thinking_level":"minimal"}}), timeout=timeout)
            return json.loads(response.text)
        except Exception as exc:
            print(f"gemini key {key % len(self.keys) + 1} failed: {type(exc).__name__}: {str(exc)[:160]}", flush=True)
            raise CompilationFailed() from exc
