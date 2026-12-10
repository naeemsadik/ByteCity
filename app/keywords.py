"""The keyword table of Rule Language section 2, as data.

Used by facts.py (to compute features), by compiler.py (to build the prompt and to
validate model output) and by the engine (to know which names are graded facts).
"""
from __future__ import annotations

from dataclasses import dataclass

OUT4 = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

KEY_NAMES = {
    ("account_id",): "the same account (account_id)",
    ("customer", "id"): "the same customer (customer.id)",
    ("card_id",): "the same card (card_id)",
    ("device_id",): "the same device (device_id)",
    ("counterparty", "account_id"): "the same payee account (counterparty.account_id)",
}

TYPE_NAMES = {
    "TRANSFER": "transfers",
    "MFS_CASHOUT": "MFS cash-outs",
    "CARD_TXN": "card payments",
    "BILL_PAY": "bill payments",
    "LOGIN": "logins",
    "DEVICE_CHANGE": "device changes",
    "PASSWORD_RESET": "password resets",
    "SIM_SWAP": "SIM swaps",
}


@dataclass(frozen=True)
class Feature:
    name: str
    types: tuple
    key: tuple
    window: int | None  # minutes; None = whole night so far
    inc: bool  # current event also counts if it qualifies
    agg: str  # count | sum | max | distinct | latest | mins_since
    field: tuple | None = None  # field read by sum/max/distinct/latest
    filt: str | None = None  # fail | ok | big10000 | small100 | newcp
    note: str = ""


F = Feature
ACCT = ("account_id",)
CUST = ("customer", "id")
CARD = ("card_id",)
DEV = ("device_id",)
CP = ("counterparty", "account_id")
AMOUNT = ("amount",)

_FEATURES: list[Feature] = [
    F("f.agents_90m", ("MFS_CASHOUT",), ACCT, 90, True, "distinct", ("agent_id",)),
    F("f.bills_20m", ("BILL_PAY",), ACCT, 20, False, "count"),
    F("f.card_30m", ("CARD_TXN",), CARD, 30, False, "count"),
    F("f.card_cnt_5m", ("CARD_TXN",), CARD, 5, False, "count"),
    F("f.card_count_10m", ("CARD_TXN",), CARD, 10, False, "count"),
    F("f.card_max_120m", ("CARD_TXN",), CARD, 120, True, "max", AMOUNT),
    F("f.card_max_30m", ("CARD_TXN",), CARD, 30, False, "max", AMOUNT),
    F("f.card_txn_15m", ("CARD_TXN",), CARD, 15, False, "count"),
    F("f.cash_count_60m", ("MFS_CASHOUT",), CUST, 60, False, "count"),
    F("f.cash_max_45m", ("MFS_CASHOUT",), ACCT, 45, False, "max", AMOUNT),
    F("f.cashouts_10m", ("MFS_CASHOUT",), ACCT, 10, False, "count"),
    F("f.cp_senders_30m", ("TRANSFER",), CP, 30, True, "distinct", ("account_id",)),
    F("f.cust_amt_60m", ("TRANSFER", "LOGIN"), CUST, 60, False, "sum", AMOUNT),
    F("f.dev_big_60m", ("TRANSFER", "MFS_CASHOUT"), DEV, 60, False, "count", None, "big10000",
      "only those whose amount is at least 10000"),
    F("f.dev_fail_30m", ("LOGIN",), DEV, 30, False, "count", None, "fail", "only failed logins (success equals false)"),
    F("f.dev_people_60m", ("LOGIN", "TRANSFER"), DEV, 60, False, "distinct", ("customer", "id")),
    F("f.devices_60m", ("LOGIN",), CUST, 60, False, "distinct", ("device_id",)),
    F("f.failed_25m", ("LOGIN",), CUST, 25, False, "count", None, "fail", "only failed logins (success equals false)"),
    *[
        F(f"f.failed_logins_{n}m", ("LOGIN",), CUST, n, False, "count", None, "fail",
          "only failed logins (success equals false)")
        for n in (20, 30, 45, 60)
    ],
    F("f.last_memo", ("TRANSFER",), ACCT, None, False, "latest", ("memo",)),
    F("f.last_out_memo", ("TRANSFER", "MFS_CASHOUT"), ACCT, None, False, "latest", ("memo",)),
    F("f.last_reset_method", ("PASSWORD_RESET",), CUST, None, False, "latest", ("method",)),
    F("f.mins_since_device_change", ("DEVICE_CHANGE",), CUST, None, False, "mins_since"),
    F("f.mins_since_fail", ("LOGIN",), CUST, None, False, "mins_since", None, "fail",
      "only failed logins (success equals false)"),
    F("f.mins_since_login", ("LOGIN",), CUST, None, False, "mins_since", None, "ok",
      "only successful logins (success equals true)"),
    F("f.mins_since_out", OUT4, ACCT, None, False, "mins_since"),
    F("f.mins_since_reset", ("PASSWORD_RESET",), CUST, None, False, "mins_since"),
    F("f.mins_since_sim_swap", ("SIM_SWAP",), CUST, None, False, "mins_since"),
    F("f.new_device", ("DEVICE_CHANGE",), CUST, None, False, "latest", ("new_device_id",)),
    F("f.out_cnt_60m", OUT4, ACCT, 60, False, "count"),
    *[F(f"f.out_count_{n}m", OUT4, ACCT, n, False, "count") for n in (10, 15, 20, 25, 30)],
    F("f.out_new_sum_90m", ("TRANSFER",), ACCT, 90, False, "sum", AMOUNT, "newcp",
      "only transfers whose counterparty.first_seen is missing or null (payee never paid before)"),
    F("f.out_sum_30m_inc", OUT4, ACCT, 30, True, "sum", AMOUNT),
    *[F(f"f.out_sum_{n}m", OUT4, ACCT, n, False, "sum", AMOUNT) for n in (15, 30, 60, 90)],
    F("f.payers_60m", ("TRANSFER",), CP, 60, False, "distinct", ("account_id",)),
    F("f.senders_15m", ("TRANSFER",), CP, 15, True, "distinct", ("account_id",)),
    F("f.senders_to_cp_60m", ("TRANSFER",), CP, 60, True, "distinct", ("account_id",)),
    F("f.small_card_10m", ("CARD_TXN",), CARD, 10, False, "count", None, "small100",
      "only those whose amount is at most 100"),
    F("f.tr_max_60m", ("TRANSFER",), ACCT, 60, False, "max", AMOUNT),
]

FEATURES: dict[str, Feature] = {f.name: f for f in _FEATURES}

BUILTINS: dict[str, str] = {
    "account.balance": "integer. What the customer could still spend from account_id just before this event "
    "(available balance). Money-out events only.",
    "txn.hour": "integer 0-23. The hour a clock in Dhaka showed when the event happened. Money-out events only.",
    "txn.geo_is_home": "boolean. Whether the event's geo is exactly customer.home_geo (the customer is in their "
    "usual city). Money-out events that carry a geo (transfer, MFS cash-out); missing on the others.",
    "txn.amount_pct_of_monthly_avg": "integer. floor(amount x 100 / max(1, avg_monthly_out)): the amount as a "
    "percentage of the customer's average monthly outgoing amount. Money-out events only.",
    "counterparty.is_new": "boolean. Whether this is a transfer to a payee this customer has never paid before "
    "(first_seen is null). Transfers only.",
    "counterparty.first_seen_days": "integer. How many days ago (Dhaka calendar) the customer first paid this payee. "
    "Missing if first_seen is null. Transfers only.",
    "counterparty.confirmed_fraud": "boolean. Whether the bank's analysts have confirmed this payee as a fraudster "
    "(a FRAUD verdict on an earlier transfer to it). Transfers only.",
    "counterparty.mins_since_beneficiary_add": "integer. Full minutes since this customer last added this payee as "
    "a beneficiary (beneficiary.account_id equal to counterparty.account_id). Missing if never. Transfers only.",
}

EVENT_FIELDS: dict[str, str] = {
    "event.type": "The event type (LOGIN, DEVICE_CHANGE, SIM_SWAP, PASSWORD_RESET, BENEFICIARY_ADD, TRANSFER, "
    "MFS_CASHOUT, CARD_TXN, BILL_PAY, SALARY_CREDIT, REMITTANCE_IN, ANALYST_VERDICT).",
    "event.amount": "The amount in whole Taka (money events).",
    "event.account_id": "The customer's own account at the bank (money events).",
    "event.customer.id": "The customer.",
    "event.customer.segment": "The customer's segment: STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY or GENERAL.",
    "event.customer.age_band": "The customer's age band: 18-25, 26-35, 36-45, 46-59 or 60+.",
    "event.customer.account_age_days": "Days since the customer's account was opened.",
    "event.customer.last_active_days": "Days since the customer was last active before tonight.",
    "event.customer.avg_monthly_out": "The customer's average monthly outgoing amount in Taka.",
    "event.customer.home_geo": "The customer's usual city or district.",
    "event.geo": "Where this event was made (transfer, MFS cash-out, login).",
    "event.device_id": "The device used (transfer, login, password reset).",
    "event.rail": "The transfer rail: NPSB, BEFTN, RTGS or INTERNAL.",
    "event.memo": "Free text the customer wrote on a transfer or MFS cash-out; may be absent or null.",
    "event.counterparty.account_id": "The payee's account (transfer).",
    "event.counterparty.bank": "The payee's bank (transfer).",
    "event.counterparty.name": "The payee's name (transfer).",
    "event.counterparty.first_seen": "The date this customer first paid this payee, or null if never (transfer).",
    "event.agent_id": "The MFS agent who paid the cash out.",
    "event.card_id": "The card used (card payment).",
    "event.merchant.id": "The merchant (card payment).",
    "event.merchant.category": "What the merchant sells, e.g. GROCERY (card payment).",
    "event.merchant.country": "The merchant's country, e.g. BD (card payment).",
    "event.entry_mode": "How the card was used: ONLINE or POS.",
    "event.biller_category": "What kind of bill, e.g. ELECTRICITY (bill payment).",
    "event.source": "Who paid the salary (salary credit).",
    "event.source_country": "Where the remittance came from (incoming remittance).",
    "event.success": "Whether the login worked (login).",
    "event.old_device_id": "The device before the change (device change).",
    "event.new_device_id": "The device after the change (device change).",
    "event.method": "How the password was reset, e.g. SMS_OTP or CALL_CENTER (password reset).",
    "event.beneficiary.account_id": "The account saved as a payee (beneficiary add).",
    "event.beneficiary.bank": "The saved payee's bank (beneficiary add).",
    "event.beneficiary.name": "The saved payee's name (beneficiary add).",
    "event.ref_seq": "The seq of the earlier event the verdict is about (analyst verdict).",
    "event.verdict": "FRAUD or LEGIT (analyst verdict).",
}

GRADED_FACTS = frozenset(BUILTINS) | frozenset(FEATURES)


def is_known_fact(name: str) -> bool:
    """True for names the compiler may emit: event.*, built-ins, defined features, unknown.*."""
    if not isinstance(name, str):
        return False
    if name in GRADED_FACTS:
        return True
    if name.startswith("event.") and len(name) > 6:
        return True
    return name.startswith("unknown.") and len(name) > 8


def _types_phrase(types: tuple) -> str:
    if types == OUT4:
        return "outgoing payments (TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY)"
    return " or ".join(TYPE_NAMES.get(t, t) for t in types) + " (" + ", ".join(types) + ")"


def describe_feature(f: Feature) -> str:
    what = _types_phrase(f.types)
    key = KEY_NAMES[f.key]
    win = (f"whose time is in the {f.window} minutes before this event (both ends included)"
           if f.window is not None else "over the whole night so far")
    filt = f"; {f.note}" if f.note else ""
    inc = "The current event ALSO counts if it qualifies." if f.inc else "The current event does not count."
    if f.agg == "count":
        body = f"Number of earlier {what} of {key}{filt}, {win}. {inc} 0 if none."
    elif f.agg == "sum":
        body = f"Sum of event.amount over earlier {what} of {key}{filt}, {win}. {inc} 0 if none."
    elif f.agg == "max":
        body = f"Largest event.amount among earlier {what} of {key}, {win}. {inc} Missing if none."
    elif f.agg == "distinct":
        fld = "event." + ".".join(f.field)
        body = f"Number of different values of {fld} among earlier {what} of {key}, {win}. {inc} 0 if none."
    elif f.agg == "latest":
        fld = "event." + ".".join(f.field)
        body = f"The {fld} of the latest earlier event among the {what} of {key}. Missing if none."
    else:  # mins_since
        body = (f"Whole minutes, rounded down, from the latest earlier event among the {what} of {key}{filt} "
                f"to this event. Missing if none.")
    return f"{f.name}: {body}"


def keyword_table_text() -> str:
    lines = ["EVENT FIELDS (fact name event.<path>, read from the current event):"]
    lines += [f"  {k}: {v}" for k, v in EVENT_FIELDS.items()]
    lines.append("")
    lines.append("BUILT-IN FACTS:")
    lines += [f"  {k}: {v}" for k, v in BUILTINS.items()]
    lines.append("")
    lines.append("FEATURES (computed from the night's history). These are the ONLY features; no other window exists:")
    lines += ["  " + describe_feature(f) for f in _FEATURES]
    lines.append("")
    lines.append(
        "Window sets that exist: f.failed_logins_{N}m with N in {20,30,45,60} (and f.failed_25m for 25); "
        "f.out_count_{N}m with N in {10,15,20,25,30} (and f.out_cnt_60m for 60); "
        "f.out_sum_{N}m with N in {15,30,60,90} (and f.out_sum_30m_inc, which includes the current event). "
        "Card payment counts by card: 5 (f.card_cnt_5m), 10 (f.card_count_10m), 15 (f.card_txn_15m), 30 (f.card_30m)."
    )
    return "\n".join(lines)
