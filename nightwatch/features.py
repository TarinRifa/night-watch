"""Exact published feature table, evaluated against processed event history."""
from datetime import datetime, timedelta

OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MISSING = object()

def path(item, dotted):
    for part in dotted.split("."):
        if not isinstance(item, dict) or part not in item:
            return MISSING
        item = item[part]
    return MISSING if item is None else item

# kind, event types, key, window, measure, filter, include current
SPECS = {
    "agents_90m": ("distinct", {"MFS_CASHOUT"}, "account_id", 90, "agent_id", None, True),
    "bills_20m": ("count", {"BILL_PAY"}, "account_id", 20, None, None, False),
    "card_30m": ("count", {"CARD_TXN"}, "card_id", 30, None, None, False),
    "card_cnt_5m": ("count", {"CARD_TXN"}, "card_id", 5, None, None, False),
    "card_count_10m": ("count", {"CARD_TXN"}, "card_id", 10, None, None, False),
    "card_max_120m": ("max", {"CARD_TXN"}, "card_id", 120, "amount", None, True),
    "card_max_30m": ("max", {"CARD_TXN"}, "card_id", 30, "amount", None, False),
    "card_txn_15m": ("count", {"CARD_TXN"}, "card_id", 15, None, None, False),
    "cash_count_60m": ("count", {"MFS_CASHOUT"}, "customer.id", 60, None, None, False),
    "cash_max_45m": ("max", {"MFS_CASHOUT"}, "account_id", 45, "amount", None, False),
    "cashouts_10m": ("count", {"MFS_CASHOUT"}, "account_id", 10, None, None, False),
    "cp_senders_30m": ("distinct", {"TRANSFER"}, "counterparty.account_id", 30, "account_id", None, True),
    "cust_amt_60m": ("sum", {"TRANSFER", "LOGIN"}, "customer.id", 60, "amount", None, False),
    "dev_big_60m": ("count", {"TRANSFER", "MFS_CASHOUT"}, "device_id", 60, None, "big", False),
    "dev_fail_30m": ("count", {"LOGIN"}, "device_id", 30, None, "failed", False),
    "dev_people_60m": ("distinct", {"LOGIN", "TRANSFER"}, "device_id", 60, "customer.id", None, False),
    "devices_60m": ("distinct", {"LOGIN"}, "customer.id", 60, "device_id", None, False),
    "failed_25m": ("count", {"LOGIN"}, "customer.id", 25, None, "failed", False),
    "out_cnt_60m": ("count", OUT, "account_id", 60, None, None, False),
    "out_new_sum_90m": ("sum", {"TRANSFER"}, "account_id", 90, "amount", "new", False),
    "out_sum_30m_inc": ("sum", OUT, "account_id", 30, "amount", None, True),
    "payers_60m": ("distinct", {"TRANSFER"}, "counterparty.account_id", 60, "account_id", None, False),
    "senders_15m": ("distinct", {"TRANSFER"}, "counterparty.account_id", 15, "account_id", None, True),
    "senders_to_cp_60m": ("distinct", {"TRANSFER"}, "counterparty.account_id", 60, "account_id", None, True),
    "small_card_10m": ("count", {"CARD_TXN"}, "card_id", 10, None, "small", False),
    "tr_max_60m": ("max", {"TRANSFER"}, "account_id", 60, "amount", None, False),
}
for n in (20, 30, 45, 60):
    SPECS[f"failed_logins_{n}m"] = ("count", {"LOGIN"}, "customer.id", n, None, "failed", False)
for n in (10, 15, 20, 25, 30):
    SPECS[f"out_count_{n}m"] = ("count", OUT, "account_id", n, None, None, False)
for n in (15, 30, 60, 90):
    SPECS[f"out_sum_{n}m"] = ("sum", OUT, "account_id", n, "amount", None, False)
LATEST = {
    "last_memo": ({"TRANSFER"}, "account_id", None, "memo"),
    "last_out_memo": ({"TRANSFER", "MFS_CASHOUT"}, "account_id", None, "memo"),
    "last_reset_method": ({"PASSWORD_RESET"}, "customer.id", None, "method"),
    "mins_since_device_change": ({"DEVICE_CHANGE"}, "customer.id", None, "ts"),
    "mins_since_fail": ({"LOGIN"}, "customer.id", "failed", "ts"),
    "mins_since_login": ({"LOGIN"}, "customer.id", "success", "ts"),
    "mins_since_out": (OUT, "account_id", None, "ts"),
    "mins_since_reset": ({"PASSWORD_RESET"}, "customer.id", None, "ts"),
    "mins_since_sim_swap": ({"SIM_SWAP"}, "customer.id", None, "ts"),
    "new_device": ({"DEVICE_CHANGE"}, "customer.id", None, "new_device_id"),
}
BUILTINS = {"account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg", "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add"}
EVENT_FIELDS = set("type amount account_id customer.id customer.segment customer.age_band customer.account_age_days customer.last_active_days customer.avg_monthly_out customer.home_geo geo device_id rail memo counterparty.account_id counterparty.bank counterparty.name counterparty.first_seen agent_id card_id merchant.id merchant.category merchant.country entry_mode biller_category source source_country success old_device_id new_device_id method beneficiary.account_id beneficiary.bank beneficiary.name ref_seq verdict".split())
KEYWORDS = {"event." + x for x in EVENT_FIELDS} | BUILTINS | {"f." + x for x in SPECS | LATEST}

def _eligible(item, types, key, current_key, now, window=None, filter_name=None):
    if item["type"] not in types or path(item, key) is MISSING or path(item, key) != current_key:
        return False
    if window is not None and not now - timedelta(minutes=window) <= datetime.fromisoformat(item["ts"]) <= now:
        return False
    if filter_name == "failed" and item.get("success") is not False:
        return False
    if filter_name == "success" and item.get("success") is not True:
        return False
    if filter_name == "new" and item.get("counterparty", {}).get("first_seen") is not None:
        return False
    if filter_name == "big" and item.get("amount", 0) < 10000:
        return False
    if filter_name == "small" and item.get("amount", 10**100) > 100:
        return False
    return True

def fact(name, event, state):
    if name not in KEYWORDS:
        return None
    if name.startswith("event."):
        x = path(event, name[6:]); return None if x is MISSING else x
    now = datetime.fromisoformat(event["ts"])
    typ = event["type"]
    if name in BUILTINS:
        if typ not in OUT: return None
        if name == "account.balance": return state.balances[event["account_id"]]
        if name == "txn.hour": return now.hour
        if name == "txn.geo_is_home": return event["geo"] == event["customer"]["home_geo"] if "geo" in event else None
        if name == "txn.amount_pct_of_monthly_avg": return event["amount"] * 100 // max(1, event["customer"]["avg_monthly_out"])
        if typ != "TRANSFER": return None
        cp = event["counterparty"]
        if name == "counterparty.is_new": return cp["first_seen"] is None
        if name == "counterparty.first_seen_days": return (now.date() - datetime.strptime(cp["first_seen"], "%Y-%m-%d").date()).days if cp["first_seen"] else None
        if name == "counterparty.confirmed_fraud": return cp["account_id"] in state.fraud_payees
        if name == "counterparty.mins_since_beneficiary_add":
            matches = [h for h in state.history if h["type"] == "BENEFICIARY_ADD" and path(h,"customer.id") == path(event,"customer.id") and path(h,"beneficiary.account_id") == cp["account_id"]]
            return int((now - datetime.fromisoformat(matches[-1]["ts"])).total_seconds() // 60) if matches else None
    key = name[2:]
    if key in LATEST:
        types, shared, filt, measure = LATEST[key]
        current_key = path(event, shared)
        if current_key is MISSING: return None
        matches = [h for h in state.history if _eligible(h, types, shared, current_key, now, filter_name=filt)]
        if not matches: return None
        x = path(matches[-1], measure)
        if x is MISSING: return None
        return int((now - datetime.fromisoformat(x)).total_seconds() // 60) if measure == "ts" else x
    kind, types, shared, window, measure, filt, include = SPECS[key]
    current_key = path(event, shared)
    if current_key is MISSING: return None
    source = state.history + ([event] if include else [])
    matches = [h for h in source if _eligible(h, types, shared, current_key, now, window, filt)]
    if kind == "count": return len(matches)
    values = [path(h, measure) for h in matches]
    values = [x for x in values if x is not MISSING]
    if kind == "sum": return sum(values)
    if kind == "max": return max(values) if values else None
    return len({(type(x).__name__, x) for x in values})
