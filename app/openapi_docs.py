"""OpenAPI description for /docs. /decide reads the raw body (exact 400 codes need hand validation),
so its request body is documented by hand here, with a demo night to send in order (seq 1 to 6)."""
from __future__ import annotations

_CUSTOMER = {"id": "C-113", "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
             "home_geo": "Rajshahi", "account_age_days": 1460, "last_active_days": 1}
_SID = "DEMO-1"

# Night 0 (P-03) rule texts: already in the compile cache, so the demo works without an OpenAI key.
_R_ATO_02 = ("Decline it as an account takeover and freeze the account when three things come together: the customer's "
             "latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this customer has never paid "
             "before, and either the amount is at least 50000 Taka or this account already made at least 1 outgoing "
             "payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before this one. Once "
             "that matches, don't check any further rules.")
_R_ATO_03 = ("If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM "
             "was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking "
             "the rest.")


def _ev(seq, etype, ts, **fields):
    return {"session_id": _SID, "seq": seq, "type": etype, "ts": ts, "received_at": ts, **fields}


EXAMPLES = {
    "1_session_start": {
        "summary": "1. SESSION_START (send first; ACK)",
        "value": _ev(1, "SESSION_START", "2026-12-10T22:30:00+06:00", config={
            "night_start": "2026-12-10T22:30:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
            "accounts": [{"account_id": "A-113", "customer_id": "C-113", "balance": 80000}],
            "rules": {"version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
                {"id": "R-ATO-02", "priority": 10, "enabled": True, "text": _R_ATO_02},
                {"id": "R-ATO-03", "priority": 20, "enabled": True, "text": _R_ATO_03}]}}),
    },
    "2_login_failed": {
        "summary": "2. LOGIN failed (ACK)",
        "value": _ev(2, "LOGIN", "2026-12-10T22:40:00+06:00", customer=_CUSTOMER, device_id="D-ff02", geo="Dhaka",
                     success=False),
    },
    "3_login_failed": {
        "summary": "3. LOGIN failed again (ACK)",
        "value": _ev(3, "LOGIN", "2026-12-10T23:03:00+06:00", customer=_CUSTOMER, device_id="D-ff02", geo="Dhaka",
                     success=False),
    },
    "4_sim_swap": {
        "summary": "4. SIM_SWAP (ACK)",
        "value": _ev(4, "SIM_SWAP", "2026-12-10T23:05:00+06:00", customer=_CUSTOMER),
    },
    "5_transfer_hold": {
        "summary": "5. TRANSFER 15000 to a new payee -> HOLD by R-ATO-03, balance_after 65000",
        "value": _ev(5, "TRANSFER", "2026-12-10T23:20:00+06:00", customer=_CUSTOMER, account_id="A-113",
                     amount=15000, rail="NPSB", device_id="D-ff02", geo="Dhaka",
                     counterparty={"account_id": "X-771", "bank": "Eastern Bank", "name": "Rakib Traders",
                                   "first_seen": None}, memo="invest bonus"),
    },
    "6_transfer_decline_freeze": {
        "summary": "6. TRANSFER 50000 to a new payee -> DECLINE by R-ATO-02 + FREEZE",
        "value": _ev(6, "TRANSFER", "2026-12-10T23:25:00+06:00", customer=_CUSTOMER, account_id="A-113",
                     amount=50000, rail="NPSB", device_id="D-ff02", geo="Dhaka",
                     counterparty={"account_id": "X-772", "bank": "Eastern Bank", "name": "Quick Cash",
                                   "first_seen": None}),
    },
    "err_missing_field": {
        "summary": "Error: TRANSFER without amount -> 400 MISSING_FIELD",
        "value": {k: v for k, v in _ev(7, "TRANSFER", "2026-12-10T23:30:00+06:00", customer=_CUSTOMER,
                                       account_id="A-113", rail="NPSB", device_id="D-ff02", geo="Dhaka",
                                       counterparty={"account_id": "X-1", "bank": "B", "name": "N",
                                                     "first_seen": None}).items()},
    },
    "err_unknown_session": {
        "summary": "Error: event for a night that never started -> 400 UNKNOWN_SESSION",
        "value": {**_ev(2, "SIM_SWAP", "2026-12-10T23:05:00+06:00", customer=_CUSTOMER), "session_id": "NO-SUCH-NIGHT"},
    },
}

DECIDE_OPENAPI = {
    "requestBody": {
        "required": True,
        "description": "One event (Problem Statement section 7). Send the demo examples in order 1 to 6; re-sending "
                       "one returns the identical stored response (idempotency); changing it gives 409.",
        "content": {"application/json": {"schema": {"type": "object", "additionalProperties": True},
                                         "examples": EXAMPLES}},
    },
    "responses": {
        "200": {"description": "Decision", "content": {"application/json": {"examples": {
            "ack": {"value": {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}},
            "hold": {"value": {"decision": "HOLD", "reason_codes": ["ACCOUNT_TAKEOVER"], "matched_rules": ["R-ATO-03"],
                               "actions": [], "balance_after": 65000,
                               "facts": {"f.mins_since_sim_swap": 15, "counterparty.is_new": True,
                                         "f.out_count_10m": 0, "f.failed_logins_45m": 2},
                               "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: ..."}}}}}},
        "400": {"description": "MALFORMED_JSON, MISSING_FIELD, INVALID_FIELD, UNKNOWN_TYPE, UNKNOWN_SESSION, "
                               "UNKNOWN_ACCOUNT", "content": {"application/json": {"example": {"error": "MISSING_FIELD"}}}},
        "409": {"description": "PAYLOAD_MISMATCH or STALE_SEQ",
                "content": {"application/json": {"example": {"error": "STALE_SEQ"}}}},
        "422": {"description": "COMPILATION_FAILED (SESSION_START / RULES_UPDATE only)",
                "content": {"application/json": {"example": {"error": "COMPILATION_FAILED"}}}},
    },
}
