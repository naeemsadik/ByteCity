"""Hand-written request validation with the exact error codes of Problem Statement 8.4.

validate(raw) -> (event_dict, None) or (None, (status, code)).
Order of checks (stop at the first problem):
  1. MALFORMED_JSON  2. envelope MISSING_FIELD  3. UNKNOWN_TYPE
  4. per-type MISSING_FIELD (incl. nested blocks)  5. INVALID_FIELD (envelope, then type fields)
Session / account checks (UNKNOWN_SESSION, UNKNOWN_ACCOUNT) need state and live in main.py.
"""
from __future__ import annotations

import orjson

from .timeutil import parse_date, parse_ts

MONEY_IN = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY = MONEY_IN | MONEY_OUT
RULE_EVENTS = frozenset({"SESSION_START", "RULES_UPDATE"})

RAILS = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
ENTRY_MODES = frozenset({"ONLINE", "POS"})
VERDICTS = frozenset({"FRAUD", "LEGIT"})
SEGMENTS = frozenset({"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"})
AGE_BANDS = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})

ENVELOPE = ("session_id", "seq", "type", "ts", "received_at")

# Field kinds -------------------------------------------------------------
STR, POS_INT, NONNEG_INT, INT1, BOOL, TS = "str", "pos_int", "nonneg_int", "int1", "bool", "ts"
OPT_STR = "opt_str"            # memo: may be absent or null
NULLABLE_DATE = "nullable_date"  # counterparty.first_seen: key required, value may be null
OBJ = "obj"
LIST = "list"


def enum(values):
    return ("enum", values)


CUSTOMER = (
    ("id", STR),
    ("segment", enum(SEGMENTS)),
    ("age_band", enum(AGE_BANDS)),
    ("account_age_days", NONNEG_INT),
    ("last_active_days", NONNEG_INT),
    ("avg_monthly_out", NONNEG_INT),
    ("home_geo", STR),
)
COUNTERPARTY = (("account_id", STR), ("bank", STR), ("name", STR), ("first_seen", NULLABLE_DATE))
MERCHANT = (("id", STR), ("category", STR), ("country", STR))
BENEFICIARY = (("account_id", STR), ("bank", STR), ("name", STR))
ACCOUNT_ROW = (("account_id", STR), ("customer_id", STR), ("balance", NONNEG_INT))
CONFIG = (
    ("night_start", TS),
    ("night_end", TS),
    ("hold_capacity_per_hour", NONNEG_INT),
    ("gap_timeout_ms", NONNEG_INT),
    ("accounts", ("list_of", ACCOUNT_ROW)),
    ("rules", ("ruleset", None)),
)


def block(spec):
    return ("block", spec)


C = ("customer", block(CUSTOMER))
ACC = ("account_id", STR)
AMT = ("amount", POS_INT)

TYPE_FIELDS: dict[str, tuple] = {
    "ANALYST_VERDICT": (("ref_seq", INT1), ("verdict", enum(VERDICTS))),
    "BENEFICIARY_ADD": (C, ("beneficiary", block(BENEFICIARY))),
    "BILL_PAY": (C, ACC, AMT, ("biller_category", STR)),
    "CARD_TXN": (C, ACC, AMT, ("card_id", STR), ("merchant", block(MERCHANT)), ("entry_mode", enum(ENTRY_MODES))),
    "DEVICE_CHANGE": (C, ("old_device_id", STR), ("new_device_id", STR)),
    "LOGIN": (C, ("device_id", STR), ("geo", STR), ("success", BOOL)),
    "MFS_CASHOUT": (C, ACC, AMT, ("agent_id", STR), ("geo", STR), ("memo", OPT_STR)),
    "PASSWORD_RESET": (C, ("device_id", STR), ("method", STR)),
    "REMITTANCE_IN": (C, ACC, AMT, ("source_country", STR)),
    "RULES_UPDATE": (("rules", ("ruleset", None)),),
    "SALARY_CREDIT": (C, ACC, AMT, ("source", STR)),
    "SESSION_END": (),
    "SESSION_START": (("config", block(CONFIG)),),
    "SIM_SWAP": (C,),
    "TRANSFER": (
        C, ACC, AMT, ("rail", enum(RAILS)), ("device_id", STR), ("geo", STR),
        ("counterparty", block(COUNTERPARTY)), ("memo", OPT_STR),
    ),
}
EVENT_TYPES = frozenset(TYPE_FIELDS)

MALFORMED = (400, "MALFORMED_JSON")
MISSING = (400, "MISSING_FIELD")
INVALID = (400, "INVALID_FIELD")
UNKNOWN_TYPE = (400, "UNKNOWN_TYPE")


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


# ---------------------------------------------------------------- missing pass
def _missing(obj: dict, spec) -> bool:
    """True if any required field (recursively) is absent or null."""
    for name, kind in spec:
        if kind == OPT_STR:
            continue
        if kind == NULLABLE_DATE:
            if name not in obj:
                return True
            continue
        v = obj.get(name)
        if v is None:
            return True
        if isinstance(kind, tuple):
            tag, sub = kind
            if tag == "block" and isinstance(v, dict) and _missing(v, sub):
                return True
            if tag == "list_of" and isinstance(v, list):
                for row in v:
                    if isinstance(row, dict) and _missing(row, sub):
                        return True
            if tag == "ruleset" and isinstance(v, dict):
                if v.get("default") is None or v.get("rules") is None:
                    return True
    return False


# ---------------------------------------------------------------- invalid pass
def _valid_value(v, kind) -> bool:
    if kind == STR:
        return isinstance(v, str)
    if kind == POS_INT:
        return _is_int(v) and v > 0
    if kind == NONNEG_INT:
        return _is_int(v) and v >= 0
    if kind == INT1:
        return _is_int(v) and v >= 1
    if kind == BOOL:
        return isinstance(v, bool)
    if kind == TS:
        return parse_ts(v) is not None
    if kind == OPT_STR:
        return v is None or isinstance(v, str)
    if kind == NULLABLE_DATE:
        return v is None or parse_date(v) is not None
    tag, sub = kind
    if tag == "enum":
        return isinstance(v, str) and v in sub
    if tag == "block":
        return isinstance(v, dict) and _valid_obj(v, sub)
    if tag == "list_of":
        return isinstance(v, list) and all(isinstance(r, dict) and _valid_obj(r, sub) for r in v)
    if tag == "ruleset":
        return (
            isinstance(v, dict)
            and isinstance(v.get("default"), dict)
            and isinstance(v.get("rules"), list)
        )
    return True


def _valid_obj(obj: dict, spec) -> bool:
    for name, kind in spec:
        if name not in obj:
            continue  # only optional fields can be absent at this point
        if not _valid_value(obj[name], kind):
            return False
    return True


def validate(raw: bytes):
    """Return (event, None) when valid, else (None, (status, code))."""
    if raw[:3] == b"\xef\xbb\xbf":  # UTF-8 byte order mark: RFC 8259 8.1 lets parsers ignore it
        raw = raw[3:]
    try:
        ev = orjson.loads(raw)
    except Exception:
        return None, MALFORMED
    if not isinstance(ev, dict):
        return None, MALFORMED

    for f in ENVELOPE:
        if ev.get(f) is None:
            return None, MISSING
    etype = ev["type"]
    if not isinstance(etype, str) or etype not in EVENT_TYPES:
        return None, UNKNOWN_TYPE
    spec = TYPE_FIELDS[etype]
    if _missing(ev, spec):
        return None, MISSING

    # envelope types
    if not isinstance(ev["session_id"], str):
        return None, INVALID
    if not _is_int(ev["seq"]) or ev["seq"] < 1:
        return None, INVALID
    t = parse_ts(ev["ts"])
    r = parse_ts(ev["received_at"])
    if t is None or r is None or r < t:
        return None, INVALID
    if not _valid_obj(ev, spec):
        return None, INVALID
    if etype == "SESSION_START":
        ids = [a["account_id"] for a in ev["config"]["accounts"]]
        if len(set(ids)) != len(ids):
            return None, INVALID
    return ev, None


def payload_hash(ev: dict) -> bytes:
    """Canonical form of the payload for duplicate detection. received_at is excluded:
    it is the network arrival time and differs between copies of the same event."""
    return orjson.dumps(
        {k: v for k, v in ev.items() if k != "received_at"}, option=orjson.OPT_SORT_KEYS
    )
