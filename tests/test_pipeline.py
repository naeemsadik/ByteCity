import asyncio

from tests.conftest import CUSTOMER, CUSTOMER2, cashout, ev, register, rule, ruleset, start, transfer

T_HOLD_BIG = register("TEST: hold transfers of 10000 or more", {"fact": "event.amount", "op": "gte", "value": 10000},
                      "HOLD", "MULE_ACTIVITY")
T_DECL_FREEZE = register("TEST: decline 50000 or more and freeze", {"fact": "event.amount", "op": "gte", "value": 50000},
                         "DECLINE", "ACCOUNT_TAKEOVER", freeze=True, stop=True)
T_DECL_FRAUD_PAYEE = register("TEST: decline confirmed fraud payee",
                              {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True},
                              "DECLINE", "MULE_ACTIVITY")


async def test_money_in_and_out_basic(client):
    assert (await client.send(start()))[0] == 200
    s, b = await client.send(ev(2, "SALARY_CREDIT", 1, customer=CUSTOMER, account_id="A-1", amount=500, source="ACME"))
    assert s == 200 and b["decision"] == "APPROVE" and b["balance_after"] == 100500 and b["reason_codes"] == ["NONE"]
    assert "facts" not in b and b["explanation"]
    s, b = await client.send(transfer(3, 2, 500))
    assert b["decision"] == "APPROVE" and b["balance_after"] == 100000 and b["facts"] == {}
    s, b = await client.send(transfer(4, 3, 100001))
    assert b["decision"] == "DECLINE" and b["reason_codes"] == ["INSUFFICIENT_FUNDS"] and b["balance_after"] == 100000
    assert b["matched_rules"] == [] and b["actions"] == [] and "facts" not in b


async def test_hold_reserves_and_capacity_per_hour(client):
    await client.send(start(rules=ruleset(rule("H", T_HOLD_BIG)), cap=2))
    b1 = (await client.send(transfer(2, 1, 10000)))[1]
    b2 = (await client.send(transfer(3, 2, 10000)))[1]
    b3 = (await client.send(transfer(4, 3, 10000)))[1]
    assert [b1["decision"], b2["decision"], b3["decision"]] == ["HOLD", "HOLD", "APPROVE"]
    assert b3["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"] and b3["matched_rules"] == ["H"]
    assert b3["balance_after"] == 70000
    # next Dhaka hour: capacity again
    b4 = (await client.send(transfer(5, 61, 10000)))[1]
    assert b4["decision"] == "HOLD" and b4["balance_after"] == 60000


async def test_verdicts_release_capture_and_ineligible(client):
    await client.send(start(rules=ruleset(rule("H", T_HOLD_BIG))))
    await client.send(transfer(2, 1, 10000))  # HOLD
    await client.send(transfer(3, 2, 20000))  # HOLD
    await client.send(transfer(4, 3, 100))  # APPROVE
    await client.send(ev(5, "ANALYST_VERDICT", 4, ref_seq=2, verdict="FRAUD"))
    b = (await client.send(transfer(6, 5, 1)))[1]
    assert b["balance_after"] == 100000 - 20000 - 100 - 1  # 10000 released
    await client.send(ev(7, "ANALYST_VERDICT", 6, ref_seq=3, verdict="LEGIT"))  # captured: no change
    await client.send(ev(8, "ANALYST_VERDICT", 7, ref_seq=2, verdict="LEGIT"))  # already resolved: nothing
    await client.send(ev(9, "ANALYST_VERDICT", 8, ref_seq=4, verdict="FRAUD"))  # not a hold: nothing
    await client.send(ev(10, "ANALYST_VERDICT", 9, ref_seq=99, verdict="FRAUD"))  # future: nothing
    b = (await client.send(transfer(11, 10, 1)))[1]
    assert b["balance_after"] == 100000 - 20000 - 100 - 1 - 1


async def test_internal_transfer_credit_rules(client):
    await client.send(start(rules=ruleset(rule("H", T_HOLD_BIG))))
    await client.send(transfer(2, 1, 500, rail="INTERNAL", cp="A-2"))  # approved: A-2 credited now
    b = (await client.send(cashout(3, 2, 5500, account="A-2", customer=CUSTOMER2)))[1]
    assert b["decision"] == "APPROVE" and b["balance_after"] == 0
    await client.send(transfer(4, 3, 10000, rail="INTERNAL", cp="A-2"))  # held: no credit yet
    b = (await client.send(cashout(5, 4, 1, account="A-2", customer=CUSTOMER2)))[1]
    assert b["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    await client.send(ev(6, "ANALYST_VERDICT", 5, ref_seq=4, verdict="LEGIT"))
    b = (await client.send(cashout(7, 6, 10000, account="A-2", customer=CUSTOMER2)))[1]
    assert b["decision"] == "HOLD" and b["balance_after"] == 0  # funds were there: LEGIT credited A-2


async def test_freeze_then_declines_but_credits_flow(client):
    await client.send(start(rules=ruleset(rule("F", T_DECL_FREEZE))))
    s, b = await client.send(transfer(2, 1, 60000))
    assert b["decision"] == "DECLINE" and b["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    assert b["balance_after"] == 100000
    b = (await client.send(transfer(3, 2, 1)))[1]
    assert b["reason_codes"] == ["ACCOUNT_FROZEN"] and b["actions"] == []
    b = (await client.send(ev(4, "REMITTANCE_IN", 3, customer=CUSTOMER, account_id="A-1", amount=5,
                              source_country="AE")))[1]
    assert b["decision"] == "APPROVE" and b["balance_after"] == 100005


async def test_confirmed_fraud_payee(client):
    await client.send(start(rules=ruleset(rule("P", T_DECL_FRAUD_PAYEE))))
    b = (await client.send(transfer(2, 1, 100, cp="X-BAD")))[1]
    assert b["decision"] == "APPROVE" and b["facts"] == {"counterparty.confirmed_fraud": False}
    await client.send(ev(3, "ANALYST_VERDICT", 2, ref_seq=2, verdict="FRAUD"))
    b = (await client.send(transfer(4, 3, 100, cp="X-BAD")))[1]
    assert b["decision"] == "DECLINE" and b["facts"] == {"counterparty.confirmed_fraud": True}


async def test_rush_on_one_account_never_overspends(client):
    await client.send(start(accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}], gap_ms=1500))
    events = [transfer(i, i, 1000) for i in range(2, 32)]
    events.reverse()
    results = await asyncio.gather(*(client.send(e) for e in events))
    approved = sum(1 for s, b in results if b["decision"] == "APPROVE")
    declined = [b for s, b in results if b["decision"] == "DECLINE"]
    assert approved == 10 and len(declined) == 20
    assert all(b["reason_codes"] == ["INSUFFICIENT_FUNDS"] for b in declined)
    assert min(b["balance_after"] for s, b in results) == 0


async def test_failed_session_start_uses_default(client, fake_llm):
    fake_llm(default=RuntimeError("down"))
    s, b = await client.send(start(rules=ruleset(rule("X", "something nobody can parse zzz"), default=("HOLD", "NONE"))))
    assert s == 422 and b == {"error": "COMPILATION_FAILED"}
    s2, b2 = await client.send(start(rules=ruleset(rule("X", "something nobody can parse zzz"), default=("HOLD", "NONE"))))
    assert (s2, b2) == (s, b)  # duplicate gets the same 422
    s, b = await client.send(transfer(2, 1, 100))
    assert b["decision"] == "HOLD" and b["matched_rules"] == [] and b["balance_after"] == 99900


async def test_failed_rules_update_keeps_previous(client, fake_llm):
    fake_llm(default=RuntimeError("down"))
    await client.send(start(rules=ruleset(rule("H", T_HOLD_BIG))))
    s, b = await client.send(ev(2, "RULES_UPDATE", 1, rules=ruleset(rule("Z", "unparseable rule text qq"))))
    assert s == 422
    b = (await client.send(transfer(3, 2, 10000)))[1]
    assert b["decision"] == "HOLD" and b["matched_rules"] == ["H"]
