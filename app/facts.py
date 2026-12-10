"""Built-in facts and f.* features computed over the night's history (Rule Language 1.5-1.6, 2)."""
from __future__ import annotations

from .keywords import BUILTINS, FEATURES, Feature
from .timeutil import dhaka_hour, parse_date, ts_date


class _Missing:
    __slots__ = ()

    def __repr__(self) -> str:
        return "MISSING"


MISSING = _Missing()

MONEY_OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
GEO_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT"})


def is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def get_path(obj, path) -> object:
    """Value at a dotted path (tuple of keys). Absent or null -> MISSING. Arrays not addressable."""
    cur = obj
    for p in path:
        if not isinstance(cur, dict) or p not in cur:
            return MISSING
        cur = cur[p]
    return MISSING if cur is None else cur


def json_tag(v) -> str:
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "num"
    if isinstance(v, str):
        return "str"
    if isinstance(v, list):
        return "list"
    if isinstance(v, dict):
        return "obj"
    return "null"


def same_value(a, b) -> bool:
    """JSON-type-strict equality (booleans are not numbers)."""
    return json_tag(a) == json_tag(b) and a == b


def _f_fail(e) -> bool:
    return e.get("success") is False


def _f_ok(e) -> bool:
    return e.get("success") is True


def _f_big(e) -> bool:
    a = e.get("amount")
    return is_int(a) and a >= 10000


def _f_small(e) -> bool:
    a = e.get("amount")
    return is_int(a) and a <= 100


def _f_newcp(e) -> bool:
    return get_path(e, ("counterparty", "first_seen")) is MISSING


FILTERS = {"fail": _f_fail, "ok": _f_ok, "big10000": _f_big, "small100": _f_small, "newcp": _f_newcp}


class FactCtx:
    """Everything a fact needs: the current event, its epoch ts, the balance before it,
    the night's confirmed fraud payees and the history indexed by event type."""

    __slots__ = ("ev", "t", "balance_before", "fraud_payees", "hist")

    def __init__(self, ev: dict, t: int, balance_before, fraud_payees, hist):
        self.ev = ev
        self.t = t
        self.balance_before = balance_before
        self.fraud_payees = fraud_payees
        self.hist = hist  # dict type -> list[(seq, t, event)] in seq order


def compute_feature(f: Feature, ctx: FactCtx):
    ev, t = ctx.ev, ctx.t
    cur = get_path(ev, f.key)
    if cur is MISSING:
        return MISSING
    filt = FILTERS.get(f.filt) if f.filt else None
    lo = t - f.window * 60 if f.window is not None else None

    found = []  # (seq, t, event) of qualifying earlier events
    for typ in f.types:
        for item in ctx.hist.get(typ, ()):
            _, te, e = item
            if lo is not None and (te < lo or te > t):
                continue
            k = get_path(e, f.key)
            if k is MISSING or not same_value(k, cur):
                continue
            if filt is not None and not filt(e):
                continue
            found.append(item)

    agg = f.agg
    if agg in ("latest", "mins_since"):
        if not found:
            return MISSING
        latest = max(found, key=lambda x: x[0])
        if agg == "mins_since":
            return (t - latest[1]) // 60
        return get_path(latest[2], f.field)

    cur_counts = f.inc and ev.get("type") in f.types and (filt is None or filt(ev))
    events = [x[2] for x in found]
    if cur_counts:
        events.append(ev)

    if agg == "count":
        return len(events)
    if agg == "sum":
        return sum(e["amount"] for e in events if is_int(e.get("amount")))
    if agg == "max":
        vals = [e["amount"] for e in events if is_int(e.get("amount"))]
        return max(vals) if vals else MISSING
    if agg == "distinct":
        vals = set()
        for e in events:
            v = get_path(e, f.field)
            if v is not MISSING:
                vals.add((json_tag(v), v if not isinstance(v, (list, dict)) else repr(v)))
        return len(vals)
    return MISSING


def compute_builtin(name: str, ctx: FactCtx):
    ev = ctx.ev
    etype = ev.get("type")
    if etype not in MONEY_OUT:
        return MISSING
    if name == "account.balance":
        return MISSING if ctx.balance_before is None else ctx.balance_before
    if name == "txn.hour":
        return dhaka_hour(ev["ts"])
    if name == "txn.geo_is_home":
        if etype not in GEO_TYPES:
            return MISSING
        geo = get_path(ev, ("geo",))
        home = get_path(ev, ("customer", "home_geo"))
        if geo is MISSING or home is MISSING:
            return MISSING
        return same_value(geo, home)
    if name == "txn.amount_pct_of_monthly_avg":
        amt = ev.get("amount")
        avg = get_path(ev, ("customer", "avg_monthly_out"))
        if not is_int(amt) or not is_int(avg):
            return MISSING
        return (amt * 100) // max(1, avg)

    if etype != "TRANSFER":
        return MISSING
    cp = ev.get("counterparty")
    if not isinstance(cp, dict):
        return MISSING
    if name == "counterparty.is_new":
        if "first_seen" not in cp:
            return MISSING
        return cp["first_seen"] is None
    if name == "counterparty.first_seen_days":
        fs = cp.get("first_seen")
        d = parse_date(fs) if fs is not None else None
        if d is None:
            return MISSING
        return (ts_date(ev["ts"]) - d).days
    cp_acct = get_path(cp, ("account_id",))
    if name == "counterparty.confirmed_fraud":
        if cp_acct is MISSING:
            return MISSING
        return cp_acct in ctx.fraud_payees
    if name == "counterparty.mins_since_beneficiary_add":
        cust = get_path(ev, ("customer", "id"))
        if cp_acct is MISSING or cust is MISSING:
            return MISSING
        best = None
        for seq, te, e in ctx.hist.get("BENEFICIARY_ADD", ()):
            if te > ctx.t:
                continue
            if not same_value(get_path(e, ("customer", "id")), cust):
                continue
            if not same_value(get_path(e, ("beneficiary", "account_id")), cp_acct):
                continue
            if best is None or seq > best[0]:
                best = (seq, te)
        if best is None:
            return MISSING
        return (ctx.t - best[1]) // 60
    return MISSING


def compute_fact(name: str, ctx: FactCtx):
    """Value of a built-in fact or feature; MISSING for anything else."""
    f = FEATURES.get(name)
    if f is not None:
        return compute_feature(f, ctx)
    if name in BUILTINS:
        return compute_builtin(name, ctx)
    return MISSING


def compute_facts(names, ctx: FactCtx) -> dict:
    return {n: compute_fact(n, ctx) for n in names}


def to_json_value(v):
    return None if v is MISSING else v
