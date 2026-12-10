"""Money pipeline (Problem Statement 10.2), ledger, holds, analyst verdicts and freezes.

All functions here run inside the session's serialized processing task, in seq order,
so the ledger can never be read or written concurrently.
"""
from __future__ import annotations

import orjson

from .engine import evaluate, make_resolver
from .facts import FactCtx, compute_facts, to_json_value
from .timeutil import hour_bucket
from .validation import MONEY_IN, MONEY_OUT

ACK_BODY = orjson.dumps({"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []})


class Hold:
    __slots__ = ("account", "amount", "credit_to")

    def __init__(self, account: str, amount: int, credit_to: str | None):
        self.account = account
        self.amount = amount
        self.credit_to = credit_to  # receiving A- account of a held INTERNAL transfer


def _fmt(v) -> str:
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, str):
        return v
    return str(v)


def _response(decision, reasons, matched, actions, balance, facts, explanation) -> dict:
    body = {
        "decision": decision,
        "reason_codes": reasons,
        "matched_rules": matched,
        "actions": actions,
        "balance_after": balance,
    }
    if facts is not None:
        body["facts"] = facts
    body["explanation"] = explanation
    return body


def process_money(sess, ev: dict, t: int) -> dict:
    etype = ev["type"]
    acct = ev["account_id"]
    amount = ev["amount"]
    bal = sess.balances

    # Step 1: money coming in. Always credited, even into a frozen account.
    if etype in MONEY_IN:
        bal[acct] += amount
        return _response("APPROVE", ["NONE"], [], [], bal[acct], None,
                         f"APPROVE: {etype} of {amount} credited to {acct}; no rules apply to money coming in.")

    # Step 2: frozen account.
    if acct in sess.frozen:
        return _response("DECLINE", ["ACCOUNT_FROZEN"], [], [], bal[acct], None,
                         f"DECLINE: account {acct} is frozen.")

    # Step 3: funds.
    if bal[acct] < amount:
        return _response("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], bal[acct], None,
                         f"DECLINE: available balance {bal[acct]} is lower than amount {amount}.")

    # Step 4: rule engine.
    rs = sess.ruleset
    ctx = FactCtx(ev, t, bal[acct], sess.fraud_payees, sess.hist)
    facts = compute_facts(rs.fact_names, ctx)
    res = evaluate(rs, make_resolver(ev, facts))
    decision, reasons = res.decision, res.reason_codes
    facts_out = {k: to_json_value(v) for k, v in facts.items()}

    # Step 5: hold capacity (per Dhaka clock hour of the event). Only final HOLDs use it.
    capacity_note = ""
    if decision == "HOLD":
        hk = hour_bucket(ev["ts"])
        used = sess.hold_used.get(hk, 0)
        if used >= sess.hold_capacity:
            decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            capacity_note = " Analyst capacity for this hour is used up, so it is approved."
        else:
            sess.hold_used[hk] = used + 1

    # Step 6: freeze.
    actions = []
    if decision == "DECLINE" and res.freeze:
        actions = [{"type": "FREEZE", "account_id": acct}]
        sess.frozen.add(acct)

    # Step 7: apply the money effect.
    credit_to = None
    if etype == "TRANSFER" and ev.get("rail") == "INTERNAL":
        credit_to = ev["counterparty"]["account_id"]
    if decision == "APPROVE":
        bal[acct] -= amount
        if credit_to is not None:
            bal[credit_to] += amount
    elif decision == "HOLD":
        bal[acct] -= amount
        sess.holds[ev["seq"]] = Hold(acct, amount, credit_to)

    if res.matched:
        why = f"{res.decision} by {', '.join(res.matched)} ({', '.join(res.reason_codes)})"
    else:
        why = f"{res.decision}: no rule matched, ruleset default ({res.reason_codes[0]})"
    if facts_out:
        why += "; facts: " + ", ".join(f"{k}={_fmt(v)}" for k, v in facts_out.items())
    explanation = why + "." + capacity_note + (" Account frozen." if actions else "")
    return _response(decision, reasons, res.matched, actions, bal[acct], facts_out, explanation)


def process_verdict(sess, ev: dict) -> None:
    ref = ev["ref_seq"]
    verdict = ev["verdict"]
    hold = sess.holds.pop(ref, None)  # only open holds are here; resolving closes them
    if hold is not None:
        if verdict == "FRAUD":
            sess.balances[hold.account] += hold.amount  # released
        else:  # LEGIT: captured; the reservation becomes the final debit
            if hold.credit_to is not None:
                sess.balances[hold.credit_to] += hold.amount
    if verdict == "FRAUD":
        ref_ev = sess.processed.get(ref)
        if ref_ev is not None and ref_ev.get("type") == "TRANSFER":
            cp = ref_ev.get("counterparty")
            if isinstance(cp, dict) and isinstance(cp.get("account_id"), str):
                sess.fraud_payees.add(cp["account_id"])


def is_money_out(etype: str) -> bool:
    return etype in MONEY_OUT
