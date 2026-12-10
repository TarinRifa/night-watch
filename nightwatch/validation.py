from datetime import datetime

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
TYPES = MONEY_IN | MONEY_OUT | {"ANALYST_VERDICT", "BENEFICIARY_ADD", "DEVICE_CHANGE", "LOGIN", "PASSWORD_RESET", "RULES_UPDATE", "SESSION_END", "SESSION_START", "SIM_SWAP"}
REQUIRED = {
    "ANALYST_VERDICT": ("ref_seq", "verdict"), "BENEFICIARY_ADD": ("customer", "beneficiary"),
    "BILL_PAY": ("customer", "account_id", "amount", "biller_category"),
    "CARD_TXN": ("customer", "account_id", "amount", "card_id", "merchant", "entry_mode"),
    "DEVICE_CHANGE": ("customer", "old_device_id", "new_device_id"),
    "LOGIN": ("customer", "device_id", "geo", "success"),
    "MFS_CASHOUT": ("customer", "account_id", "amount", "agent_id", "geo"),
    "PASSWORD_RESET": ("customer", "device_id", "method"),
    "REMITTANCE_IN": ("customer", "account_id", "amount", "source_country"),
    "RULES_UPDATE": ("rules",), "SALARY_CREDIT": ("customer", "account_id", "amount", "source"),
    "SESSION_END": (), "SESSION_START": ("config",), "SIM_SWAP": ("customer",),
    "TRANSFER": ("customer", "account_id", "amount", "rail", "device_id", "geo", "counterparty"),
}
CUSTOMER = ("id", "segment", "age_band", "avg_monthly_out", "home_geo", "account_age_days", "last_active_days")
BLOCKS = {"customer": CUSTOMER, "counterparty": ("account_id", "bank", "name", "first_seen"), "beneficiary": ("account_id", "bank", "name"), "merchant": ("id", "category", "country")}
ENUMS = {"rail": {"NPSB", "BEFTN", "RTGS", "INTERNAL"}, "entry_mode": {"ONLINE", "POS"}, "verdict": {"FRAUD", "LEGIT"}, "segment": {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}, "age_band": {"18-25", "26-35", "36-45", "46-59", "60+"}}
INTS = {"seq", "amount", "ref_seq", "account_age_days", "last_active_days", "avg_monthly_out", "balance", "hold_capacity_per_hour", "gap_timeout_ms"}

class BadEvent(Exception):
    def __init__(self, code: str):
        self.code = code

def timestamp(value):
    if not isinstance(value, str):
        raise BadEvent("INVALID_FIELD")
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        raise BadEvent("INVALID_FIELD") from None
    if dt.utcoffset() is None or dt.utcoffset().total_seconds() != 21600 or dt.microsecond or len(value) != 25:
        raise BadEvent("INVALID_FIELD")
    return dt

def check_value(name, value):
    if name in INTS:
        if type(value) is not int or (name in {"seq", "amount", "ref_seq"} and value <= 0) or (name in {"balance", "hold_capacity_per_hour", "gap_timeout_ms", "avg_monthly_out", "account_age_days", "last_active_days"} and value < 0):
            raise BadEvent("INVALID_FIELD")
    elif name in ENUMS:
        if value not in ENUMS[name]:
            raise BadEvent("INVALID_FIELD")
    elif name == "success":
        if type(value) is not bool:
            raise BadEvent("INVALID_FIELD")
    elif name == "first_seen":
        if value is not None:
            try:
                datetime.strptime(value, "%Y-%m-%d")
            except (ValueError, TypeError):
                raise BadEvent("INVALID_FIELD") from None
    elif not isinstance(value, str):
        raise BadEvent("INVALID_FIELD")

def check_block(block, fields):
    if not isinstance(block, dict):
        raise BadEvent("INVALID_FIELD")
    for field in fields:
        if field not in block or (block[field] is None and field != "first_seen"):
            raise BadEvent("MISSING_FIELD")
        check_value(field, block[field])

def validate(event, sessions):
    if not isinstance(event, dict):
        raise BadEvent("MALFORMED_JSON")
    for field in ("session_id", "seq", "type", "ts", "received_at"):
        if field not in event or event[field] is None:
            raise BadEvent("MISSING_FIELD")
    for field in ("session_id", "seq"):
        check_value(field, event[field])
    if event["type"] == "SESSION_START" and event["seq"] != 1:
        raise BadEvent("INVALID_FIELD")
    if not isinstance(event["type"], str):
        raise BadEvent("INVALID_FIELD")
    if event["type"] not in TYPES:
        raise BadEvent("UNKNOWN_TYPE")
    timestamp(event["ts"]); timestamp(event["received_at"])
    if event["type"] != "SESSION_START" and event["session_id"] not in sessions:
        raise BadEvent("UNKNOWN_SESSION")
    for field in REQUIRED[event["type"]]:
        if field not in event or event[field] is None:
            raise BadEvent("MISSING_FIELD")
        if field in BLOCKS:
            check_block(event[field], BLOCKS[field])
        elif field not in {"config", "rules"}:
            check_value(field, event[field])
    if event["type"] in MONEY_IN | MONEY_OUT:
        accounts = (event["config"] if event["type"] == "SESSION_START" else sessions[event["session_id"]].config)["accounts"]
        ids = {a["account_id"] for a in accounts}
        if event["account_id"] not in ids or (event["type"] == "TRANSFER" and event["rail"] == "INTERNAL" and event["counterparty"]["account_id"] not in ids):
            raise BadEvent("UNKNOWN_ACCOUNT")
    if event["type"] == "SESSION_START":
        config = event["config"]
        if not isinstance(config, dict):
            raise BadEvent("INVALID_FIELD")
        for key in ("night_start", "night_end", "hold_capacity_per_hour", "gap_timeout_ms", "accounts", "rules"):
            if key not in config or config[key] is None:
                raise BadEvent("MISSING_FIELD")
        timestamp(config["night_start"]); timestamp(config["night_end"])
        check_value("hold_capacity_per_hour", config["hold_capacity_per_hour"])
        check_value("gap_timeout_ms", config["gap_timeout_ms"])
        if not isinstance(config["accounts"], list):
            raise BadEvent("INVALID_FIELD")
        for account in config["accounts"]:
            check_block(account, ("account_id", "customer_id", "balance"))
    return event
