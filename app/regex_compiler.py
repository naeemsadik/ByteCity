"""Deterministic fallback compiler for common desk phrasings (no LLM, cannot be injected).

It is deliberately conservative: it returns None unless every content-bearing piece of the
condition is recognized, so an unfamiliar rule yields 422 instead of a silent mistranslation.
Also provides outcome extraction used by the compiler's literal cross-check.
"""
from __future__ import annotations

import re

QUOTE_RE = re.compile(r'["“”]([^"“”]*)["“”]')

REASON_PHRASES = {
    "account takeover": "ACCOUNT_TAKEOVER",
    "mule activity": "MULE_ACTIVITY",
    "social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "card testing": "CARD_TESTING",
    "dormant reactivation": "DORMANT_REACTIVATION",
    "no fraud reason": "NONE",
}
_DEC_LOOSE = re.compile(r"\b(approv(?:e|ed|es|ing)|hold|held|declin(?:e|ed|es|ing))\b", re.I)
_DEC_STRICT = re.compile(r"\b(approve|hold|decline)\s+it\b", re.I)
_STOP_TRUE = re.compile(r"\b(?:don'?t|do not|never)\s+check\s+any\s+(?:further|more|other)\s+rules?\b", re.I)
_STOP_FALSE = re.compile(r"\bkeep\s+checking\b", re.I)
_FREEZE = re.compile(r"\bfreeze\b", re.I)


def unquoted(text: str) -> str:
    return QUOTE_RE.sub(" ", text)


def outcome_signals(text: str) -> dict:
    """Outcome words found outside double quotes."""
    t = unquoted(text)
    decs = set()
    for m in _DEC_LOOSE.finditer(t):
        w = m.group(1).lower()
        decs.add("APPROVE" if w.startswith("approv") else "DECLINE" if w.startswith("declin") else "HOLD")
    strict = {m.group(1).upper() for m in _DEC_STRICT.finditer(t)}
    low = t.lower()
    reasons = {code for phrase, code in REASON_PHRASES.items() if phrase in low}
    stop_t, stop_f = bool(_STOP_TRUE.search(t)), bool(_STOP_FALSE.search(t))
    return {
        "decisions": decs,
        "strict_decisions": strict,
        "reasons": reasons,
        "freeze": bool(_FREEZE.search(t)),
        "stop": True if stop_t and not stop_f else False if stop_f and not stop_t else None,
    }


# ------------------------------------------------------------------ condition parsing
_REMOVE = [
    re.compile(r"\b(?:then\s+)?(?:approve|hold|decline)\s+it(?:\s+for\s+(?:the\s+)?analysts)?", re.I),
    re.compile(r"\bas\s+(?:an?\s+)?(?:account takeover|mule activity|social engineering scam|card testing|"
               r"dormant reactivation)\b", re.I),
    re.compile(r"\bwith no fraud reason\b", re.I),
    re.compile(r"\bfreeze the account\b", re.I),
    re.compile(r"\b(?:once that matches,?\s*)?(?:don'?t|do not)\s+check\s+any\s+further\s+rules\b", re.I),
    re.compile(r"\bkeep\s+checking\s+the\s+rest\b", re.I),
]
_SPLIT = re.compile(r"[.;:,]|\band\b(?!\s+(?:more|less)\b)", re.I)
_OR_SPLIT = re.compile(r"\s+or\s+(?!more\b|less\b)", re.I)
_LIST_RE = re.compile(
    r"(is one of|is none of|contains any of these(?:,?\s*ignoring case)?)\s*:?\s*(q\d+(?:\s*(?:,\s*)?(?:(?:and|or)\s+)?q\d+)*)",
    re.I,
)
_WINDOW = re.compile(r"\b(?:in|during|within)?\s*the\s+(\d+)\s+minutes\s+before\b", re.I)
_CONTENT = re.compile(
    r"\d|\bq\d+\b|\bl\d+\b|amount|balance|sim|log\s?in|payee|paid|outgoing|transfer|cash|card|bill|device|password|"
    r"reset|memo|merchant|country|rail|rtgs|npsb|beftn|internal|segment|elderly|student|salaried|business|expat|"
    r"aged|hour|home|percent|average|beneficiar|fraud|agent|minutes|days|missing|not the case|online|pos\b",
    re.I,
)

FAILED_WINDOWS = {20: "f.failed_logins_20m", 30: "f.failed_logins_30m", 45: "f.failed_logins_45m",
                  60: "f.failed_logins_60m", 25: "f.failed_25m"}
OUT_COUNT = {10: "f.out_count_10m", 15: "f.out_count_15m", 20: "f.out_count_20m", 25: "f.out_count_25m",
             30: "f.out_count_30m", 60: "f.out_cnt_60m"}
OUT_SUM = {15: "f.out_sum_15m", 30: "f.out_sum_30m", 60: "f.out_sum_60m", 90: "f.out_sum_90m"}
FIELD_WORDS = [
    (r"\bmemo\b", "event.memo"),
    (r"merchant'?s? country|country of the merchant", "event.merchant.country"),
    (r"merchant'?s? category|category of the merchant|merchant sells", "event.merchant.category"),
    (r"biller category|kind of bill|bill category", "event.biller_category"),
    (r"reset method|password was reset|method", "event.method"),
    (r"source country|remittance came from", "event.source_country"),
    (r"\brail\b", "event.rail"),
    (r"payee'?s? bank", "event.counterparty.bank"),
    (r"payee'?s? name", "event.counterparty.name"),
    (r"\bagent\b", "event.agent_id"),
    (r"home city|home district|usual city", "event.customer.home_geo"),
    (r"\bgeo\b|made from|city or district", "event.geo"),
]
SEGMENTS = {"elderly": "ELDERLY", "student": "STUDENT", "salaried": "SALARIED", "business": "BUSINESS",
            "expat": "EXPAT_FAMILY", "general": "GENERAL"}


def _cmp(piece: str):
    """Find the comparison (op, number) in a piece whose window has been removed."""
    m = re.search(r"(-?\d+)\s*(?:taka\s*|minutes?\s*|times?\s*|percent\s*|days?\s*)?(?:ago\s+)?or\s+(more|less)\b", piece)
    if m:
        return ("gte" if m.group(2) == "more" else "lte"), int(m.group(1))
    for pat, op in ((r"\bat least\s+(-?\d+)", "gte"), (r"\bno more than\s+(-?\d+)", "lte"),
                    (r"(?<!no )\bmore than\s+(-?\d+)", "gt"), (r"\bless than\s+(-?\d+)", "lt"),
                    (r"\bis not equal to\s+(-?\d+)", "neq"), (r"\bis something other than\s+(-?\d+)", "neq")):
        m = re.search(pat, piece)
        if m:
            return op, int(m.group(1))
    m = re.search(r"\b(?:is|equals?|was)\s+(?:exactly\s+)?(-?\d+)\b", piece)
    if m:
        return "eq", int(m.group(1))
    return None


def _atom(piece: str, quotes: list, lists: dict):
    p = piece.strip().lower()
    neg = False
    m = re.search(r"\bit is not the case that\b", p)
    if m:
        neg = True
        p = p[m.end():]
    w = _WINDOW.search(p)
    window = int(w.group(1)) if w else None
    body = _WINDOW.sub(" ", p) if w else p
    leaf = None

    def fact_cmp(fact):
        c = _cmp(body)
        return None if c is None else {"fact": fact, "op": c[0], "value": c[1]}

    lm = re.search(r"\b(contains_any|not_in|in) l(\d+)\b", p)
    qm = re.search(r"\b(is not equal to|is something other than|is|equals?) q(\d+)\b", p)
    field = None
    for pat, f in FIELD_WORDS:
        if re.search(pat, p):
            field = f
            break
    if field is not None and (lm or qm):
        rest = re.sub(r"\b(?:contains_any|not_in|in) l\d+\b|\bq\d+\b", " ", p)
        if re.search(r"\d|amount|balance|minutes|payee|sim\b|login|log in", rest):
            return None  # more than one condition in this piece: refuse rather than drop one
        if lm:
            leaf = {"fact": field, "op": lm.group(1), "value": lists[int(lm.group(2))][1]}
        else:
            leaf = {"fact": field, "op": "eq" if qm.group(1) in ("is", "equals", "equal") else "neq",
                    "value": quotes[int(qm.group(2))]}
        return {"not": leaf} if neg else leaf
    if "sim" in p and "swap" in p:
        leaf = fact_cmp("f.mins_since_sim_swap")
    elif "password" in p and "reset" in p and "minutes" in p:
        leaf = fact_cmp("f.mins_since_reset")
    elif re.search(r"device change|changed (?:their |the )?device", p) and "minutes" in p:
        leaf = fact_cmp("f.mins_since_device_change")
    elif re.search(r"fail(?:ed)?\s+(?:to\s+)?log\s?in|failed log\s?ins?", p):
        if window is None:
            return None
        if "device" in p:
            name = "f.dev_fail_30m" if window == 30 else f"unknown.dev_failed_logins_{window}m"
        else:
            name = FAILED_WINDOWS.get(window, f"unknown.failed_logins_{window}m")
        leaf = fact_cmp(name)
    elif "outgoing" in p:
        if window is None:
            if "minutes" in p and ("since" in p or "ago" in p):
                leaf = fact_cmp("f.mins_since_out")
            else:
                return None
        elif re.search(r"\b(total|sum|worth|add up|added up)\b", p):
            if window == 30 and re.search(r"includ|counting this", p):
                name = "f.out_sum_30m_inc"
            else:
                name = OUT_SUM.get(window, f"unknown.out_sum_{window}m")
            leaf = fact_cmp(name)
        else:
            leaf = fact_cmp(OUT_COUNT.get(window, f"unknown.out_count_{window}m"))
    elif re.search(r"never paid|new payee|not paid (?:them |this payee )?before", p):
        leaf = {"fact": "counterparty.is_new", "op": "eq", "value": True}
    elif "confirmed" in p and "fraud" in p:
        leaf = {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}
    elif "percent" in p and "average" in p:
        leaf = fact_cmp("txn.amount_pct_of_monthly_avg")
    elif "balance" in p:
        leaf = fact_cmp("account.balance")
    elif re.search(r"\bhour\b", p):
        leaf = fact_cmp("txn.hour")
    elif "amount" in p:
        leaf = fact_cmp("event.amount")
    elif re.search(r"aged 60 or more|aged 60\+", p):
        leaf = {"fact": "event.customer.age_band", "op": "eq", "value": "60+"}
    elif any(k in p for k in SEGMENTS) and "customer" in p:
        seg = next(v for k, v in SEGMENTS.items() if k in p)
        leaf = {"fact": "event.customer.segment", "op": "eq", "value": seg}
    elif re.search(r"\b(rtgs|npsb|beftn)\b", p) and ("sent" in p or "rail" in p):
        leaf = {"fact": "event.rail", "op": "eq", "value": re.search(r"\b(rtgs|npsb|beftn)\b", p).group(1).upper()}
    if leaf is None:
        return None
    return {"not": leaf} if neg else leaf


def _pieces_to_conds(pieces, quotes, lists):
    conds = []
    for raw in pieces:
        piece = raw.strip()
        if not piece:
            continue
        em = re.search(r"\beither\b", piece, re.I)
        if em:
            subs = [s for s in _OR_SPLIT.split(piece[em.end():]) if s.strip()]
            group = []
            for s in subs:
                a = _atom(s, quotes, lists)
                if a is None:
                    return None
                group.append(a)
            if len(group) < 2:
                return None
            conds.append({"any": group})
            continue
        if not _CONTENT.search(piece):
            continue  # filler such as "when three things come together"
        a = _atom(piece, quotes, lists)
        if a is None:
            return None
        conds.append(a)
    return conds


def regex_compile(text: str):
    if not isinstance(text, str):
        return None
    sig = outcome_signals(text)
    if len(sig["strict_decisions"]) != 1 or len(sig["reasons"]) != 1 or sig["stop"] is None:
        return None
    decision = next(iter(sig["strict_decisions"]))
    reason = next(iter(sig["reasons"]))

    quotes: list = []

    def _q(m):
        quotes.append(m.group(1))
        return f" q{len(quotes) - 1} "

    t = QUOTE_RE.sub(_q, text)
    t = re.sub(r"\([^)]*\)", " ", t)
    for pat in _REMOVE:
        t = pat.sub(" ", t)
    lists: dict = {}

    def _l(m):
        idx = [int(x) for x in re.findall(r"q(\d+)", m.group(2), re.I)]
        kind = m.group(1).lower()
        op = "contains_any" if kind.startswith("contains") else "not_in" if "none" in kind else "in"
        lists[len(lists)] = (op, [quotes[i] for i in idx])
        return f" {op} l{len(lists) - 1} "

    t = _LIST_RE.sub(_l, t)
    if re.search(r"\b(?:any one of these|all of these|both)\b.*\beither\b", t, re.I):
        pass  # nested groups beyond one either-group are not supported; parsing below may still fail safely
    conds = _pieces_to_conds(_SPLIT.split(t), quotes, lists)
    if not conds:
        return None
    when = conds[0] if len(conds) == 1 else {"all": conds}
    return {"when": when,
            "then": {"decision": decision, "reason": reason, "freeze": sig["freeze"] and decision == "DECLINE"},
            "stop": sig["stop"]}
