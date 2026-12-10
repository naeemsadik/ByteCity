# Example nights for manual testing

Run them with the sender. It prints every request, its status, response time and full body:

```powershell
.venv\Scripts\python scripts\send_event.py examples\demo_night.json --fresh
.venv\Scripts\python scripts\send_event.py examples\full_night.json --fresh
.venv\Scripts\python scripts\send_event.py examples\error_cases.json --fresh
```

`--fresh` gives the night a new `session_id` so a file can be re-run. Without it, a second run returns the
stored first answers, because duplicates are idempotent. Add `--url https://<domain>` to target a deployment.

## demo_night.json (Night 0 rules, cached: no OpenAI call)
| seq | event | expected |
|---|---|---|
| 1-4 | SESSION_START, 2 failed LOGINs, SIM_SWAP | ACK |
| 5 | TRANSFER 15000 to a new payee | HOLD, R-ATO-03, ACCOUNT_TAKEOVER, balance 65000 |
| 6 | TRANSFER 50000 to a new payee | DECLINE, R-ATO-02, FREEZE A-113 |
| 7 | SESSION_END | ACK |

## full_night.json (3 new rule texts: needs OPENAI_API_KEY, SESSION_START takes about 2 s)
| seq | event | expected |
|---|---|---|
| 1 | SESSION_START (6 rules, one disabled) | ACK |
| 2 | SALARY_CREDIT 5000 to A-1 | APPROVE, balance 105000 |
| 3-5 | 3 card payments, card K-9 (A-2) | APPROVE |
| 6 | 4th card payment within 10 min | DECLINE, R-CARD-01, CARD_TESTING |
| 7 | TRANSFER, memo "Lottery PRIZE..." | DECLINE, R-SES-01, SOCIAL_ENGINEERING_SCAM (stop) |
| 8 | MFS_CASHOUT 20000 | APPROVE (30-min outgoing total 25000 < 30000) |
| 9 | BILL_PAY 6000 | HOLD, R-MULE-01, MULE_ACTIVITY (total 45000), balance 79000 |
| 10 | ANALYST_VERDICT LEGIT on seq 9 | ACK (hold captured: balance stays 79000) |
| 11 | SIM_SWAP | ACK |
| 12 | TRANSFER 60000 to a new payee | DECLINE, R-ATO-02, FREEZE A-1 |
| 13 | TRANSFER from frozen A-1 | DECLINE, ACCOUNT_FROZEN |
| 14 | REMITTANCE_IN 1000 to frozen A-1 | APPROVE, balance 80000 (credits still flow) |
| 15 | TRANSFER 50000 from A-2 (18800 available) | DECLINE, INSUFFICIENT_FUNDS |
| 16 | SESSION_END | ACK |

## error_cases.json
| request | expected |
|---|---|
| seq 2 without amount / amount 100.0 / rail SWIFT | 400 MISSING_FIELD / INVALID_FIELD / INVALID_FIELD |
| type WIRE_TRANSFER / account A-404 / unknown session | 400 UNKNOWN_TYPE / UNKNOWN_ACCOUNT / UNKNOWN_SESSION |
| valid seq 2 (none of the 400s used up the seq) | 200 APPROVE |
| same seq 2 again | identical stored answer |
| seq 2 with a different amount | 409 PAYLOAD_MISMATCH |
| seq 4 while seq 3 is missing | waits 1.5 s (gap timeout), gives up seq 3, APPROVE |
| seq 3 arriving late | 409 STALE_SEQ |
