import asyncio

import orjson

from tests.conftest import CUSTOMER, ev, login, register, rule, ruleset, start, transfer

T_HOLD = register("TEST2: hold 10000 or more", {"fact": "event.amount", "op": "gte", "value": 10000},
                  "HOLD", "MULE_ACTIVITY")


async def test_reversed_delivery_processes_in_seq_order(client):
    await client.send(start(accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 1500}]))
    # seq 2 credit must be applied before seq 3 debit even though 3 arrives first
    credit = ev(2, "SALARY_CREDIT", 1, customer=CUSTOMER, account_id="A-1", amount=1000, source="ACME")
    r3, r2 = await asyncio.gather(client.send(transfer(3, 2, 2000)), client.send(credit))
    assert r2[1]["balance_after"] == 2500
    assert r3[1]["decision"] == "APPROVE" and r3[1]["balance_after"] == 500


async def test_gap_timeout_then_stale(client):
    await client.send(start(gap_ms=200))
    s, b = await client.send(transfer(3, 2, 100))  # seq 2 never comes
    assert s == 200 and b["decision"] == "APPROVE"
    s, b = await client.send(login(2, 1))
    assert (s, b) == (409, {"error": "STALE_SEQ"})


async def test_consecutive_gaps_do_not_stack(client):
    await client.send(start(gap_ms=300))
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    s, b = await client.send(transfer(5, 4, 100))  # 2, 3, 4 all lost
    assert s == 200 and loop.time() - t0 < 0.8


async def test_duplicate_returns_identical_response_even_after_rules_change(client):
    await client.send(start(rules=ruleset(rule("H", T_HOLD))))
    first = await client.send(transfer(2, 1, 10000))
    assert first[1]["decision"] == "HOLD"
    await client.send(ev(3, "RULES_UPDATE", 2, rules=ruleset()))
    dup = transfer(2, 1, 10000)
    dup["received_at"] = "2026-12-10T22:05:00+06:00"  # network time differs: still a duplicate
    assert await client.send(dup) == first


async def test_payload_mismatch(client):
    await client.send(start())
    await client.send(transfer(2, 1, 100))
    assert await client.send(transfer(2, 1, 101)) == (409, {"error": "PAYLOAD_MISMATCH"})


async def test_duplicate_of_buffered_event_waits_for_same_response(client):
    await client.send(start(gap_ms=1500))
    t3 = transfer(3, 2, 100)
    a = asyncio.create_task(client.send(t3))
    await asyncio.sleep(0.05)
    b = asyncio.create_task(client.send(t3))
    mismatch = await client.send(transfer(3, 2, 999))
    assert mismatch == (409, {"error": "PAYLOAD_MISMATCH"})
    await asyncio.sleep(0.05)
    c = await client.send(login(2, 1))
    assert c[0] == 200
    ra, rb = await a, await b
    assert ra == rb and ra[1]["balance_after"] == 99900


async def test_invalid_event_does_not_consume_seq(client):
    await client.send(start(gap_ms=1500))
    bad = transfer(2, 1, "100")
    assert await client.send(bad) == (400, {"error": "INVALID_FIELD"})
    s, b = await client.send(transfer(2, 1, 100))
    assert s == 200 and b["balance_after"] == 99900


async def test_sessions_are_isolated(client):
    await client.send(start(sid="N1"))
    await client.send(start(sid="N2"))
    await client.send(transfer(2, 1, 100, sid="N1"))
    s, b = await client.send(transfer(2, 1, 100, sid="N2"))
    assert b["balance_after"] == 99900
    assert await client.send(transfer(2, 1, 100, sid="N3")) == (400, {"error": "UNKNOWN_SESSION"})


async def test_raw_bytes_identical_for_duplicates(client):
    await client.send(start())
    e = orjson.dumps(transfer(2, 1, 100))
    r1 = await client.c.post("/decide", content=e)
    r2 = await client.c.post("/decide", content=e)
    assert r1.content == r2.content and r1.status_code == r2.status_code == 200
