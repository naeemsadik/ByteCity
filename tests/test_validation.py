import pytest

from tests.conftest import CUSTOMER, ev, start, transfer


@pytest.mark.parametrize("raw,code", [
    (b"{not json", "MALFORMED_JSON"),
    (b"[1,2]", "MALFORMED_JSON"),
    (b'"str"', "MALFORMED_JSON"),
])
async def test_malformed(client, raw, code):
    assert await client.send(raw) == (400, {"error": code})


async def test_validation_codes(client):
    await client.send(start())
    good = transfer(2, 1, 100)

    async def check(mut, code, status=400):
        e = transfer(2, 1, 100)
        mut(e)
        assert await client.send(e) == (status, {"error": code}), code

    await check(lambda e: e.pop("seq"), "MISSING_FIELD")
    await check(lambda e: e.update(ts=None), "MISSING_FIELD")
    await check(lambda e: e.pop("type"), "MISSING_FIELD")
    await check(lambda e: e.update(type="WIRE"), "UNKNOWN_TYPE")
    await check(lambda e: e.pop("amount"), "MISSING_FIELD")
    await check(lambda e: e["counterparty"].pop("first_seen"), "MISSING_FIELD")
    await check(lambda e: e["customer"].pop("segment"), "MISSING_FIELD")
    await check(lambda e: e.update(amount=5.0), "INVALID_FIELD")
    await check(lambda e: e.update(amount=0), "INVALID_FIELD")
    await check(lambda e: e.update(amount=True), "INVALID_FIELD")
    await check(lambda e: e.update(rail="SWIFT"), "INVALID_FIELD")
    await check(lambda e: e.update(seq=0), "INVALID_FIELD")
    await check(lambda e: e.update(seq=True), "INVALID_FIELD")
    await check(lambda e: e.update(ts="2026-12-10 22:00:00"), "INVALID_FIELD")
    await check(lambda e: e.update(ts="2026-02-30T22:00:00+06:00"), "INVALID_FIELD")
    await check(lambda e: e.update(memo=5), "INVALID_FIELD")
    await check(lambda e: e["customer"].update(age_band="61+"), "INVALID_FIELD")
    await check(lambda e: e.update(account_id="A-404"), "UNKNOWN_ACCOUNT")
    await check(lambda e: e.update(rail="INTERNAL"), "UNKNOWN_ACCOUNT")  # X-9 not a night account
    # memo absent or null is fine; nothing above consumed seq 2
    good.pop("memo", None)
    s, b = await client.send(good)
    assert s == 200 and b["balance_after"] == 99900


async def test_unknown_session_and_types(client):
    assert await client.send(ev(2, "SIM_SWAP", 1, sid="nope", customer=CUSTOMER)) == (400, {"error": "UNKNOWN_SESSION"})
    await client.send(start())
    assert (await client.send(ev(2, "LOGIN", 1, customer=CUSTOMER, device_id="D", geo="G", success="no")))[1] == {
        "error": "INVALID_FIELD"}
    assert (await client.send(ev(2, "ANALYST_VERDICT", 1, ref_seq=1, verdict="MAYBE")))[1] == {"error": "INVALID_FIELD"}
    s, b = await client.send(ev(2, "SESSION_END", 1))
    assert s == 200 and b == {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


async def test_utf8_bom_is_ignored_but_utf16_is_malformed(client):
    import orjson
    body = orjson.dumps(start())
    s, b = await client.send(b"\xef\xbb\xbf" + body)  # e.g. PowerShell Set-Content -Encoding utf8
    assert s == 200 and b["decision"] == "ACK"
    s, b = await client.send(body.decode().encode("utf-16"))  # e.g. PowerShell Out-File
    assert (s, b) == (400, {"error": "MALFORMED_JSON"})


async def test_health(client):
    r = await client.c.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
