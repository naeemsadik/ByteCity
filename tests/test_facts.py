from app.facts import MISSING, FactCtx, compute_fact
from app.timeutil import parse_ts
from tests.conftest import CUSTOMER, CUSTOMER2, card, cashout, ev, login, transfer


def ctx_for(history, current, balance=1000, fraud=()):
    hist = {}
    for e in history:
        hist.setdefault(e["type"], []).append((e["seq"], parse_ts(e["ts"]), e))
    return FactCtx(current, parse_ts(current["ts"]), balance, set(fraud), hist)


def f(name, history, current, **kw):
    return compute_fact(name, ctx_for(history, current, **kw))


def test_window_edges_inclusive():
    hist = [transfer(1, 0, 100), transfer(2, 5, 100)]
    cur = transfer(3, 10, 100)
    assert f("f.out_count_10m", hist, cur) == 2  # minute 0 is exactly t-10min: included
    cur = ev(3, "BILL_PAY", 11, customer=CUSTOMER, account_id="A-1", amount=1, biller_category="GAS")
    assert f("f.out_count_10m", hist, cur) == 1


def test_counts_and_sums_ignore_current_unless_inc():
    hist = [transfer(1, 0, 100), cashout(2, 1, 200), card(3, 2, 300)]
    cur = transfer(4, 3, 1000)
    assert f("f.out_count_10m", hist, cur) == 3
    assert f("f.out_sum_15m", hist, cur) == 600
    assert f("f.out_sum_30m_inc", hist, cur) == 1600
    assert f("f.tr_max_60m", hist, cur) == 100
    assert f("f.tr_max_60m", [], cur) is MISSING
    assert f("f.out_count_10m", [], cur) == 0


def test_key_must_match_and_missing_key():
    hist = [transfer(1, 0, 100, account="A-2", customer=CUSTOMER2)]
    cur = transfer(2, 1, 100)
    assert f("f.out_count_10m", hist, cur) == 0
    # MFS cash-out has no device_id: device-keyed feature is missing on it
    assert f("f.dev_big_60m", [], cashout(1, 1, 50000)) is MISSING
    # card_id missing on a transfer
    assert f("f.card_30m", [], cur) is MISSING


def test_inc_only_if_current_qualifies():
    hist = [cashout(1, 0, 100, agent="AG-1"), cashout(2, 5, 100, agent="AG-2")]
    assert f("f.agents_90m", hist, cashout(3, 6, 100, agent="AG-3")) == 3
    assert f("f.agents_90m", hist, cashout(3, 6, 100, agent="AG-1")) == 2
    # a transfer is not an MFS cash-out: current does not count
    assert f("f.agents_90m", hist, transfer(3, 6, 100)) == 2


def test_card_max_inc_and_small_card_filter():
    hist = [card(1, 0, 50), card(2, 1, 5000), card(3, 2, 100)]
    assert f("f.card_max_120m", hist, card(4, 3, 9000)) == 9000
    assert f("f.card_max_30m", hist, card(4, 3, 9000)) == 5000
    assert f("f.small_card_10m", hist, card(4, 3, 9000)) == 2


def test_failed_logins_and_mins_since():
    hist = [login(1, 0, False), login(2, 20, False), login(3, 25, True), ev(4, "SIM_SWAP", 30, customer=CUSTOMER)]
    cur = transfer(5, 45, 100)
    assert f("f.failed_logins_45m", hist, cur) == 2
    assert f("f.failed_logins_20m", hist, cur) == 0  # window [25, 45]: the failure at minute 20 is outside
    assert f("f.failed_25m", hist, cur) == 1
    assert f("f.mins_since_sim_swap", hist, cur) == 15
    assert f("f.mins_since_login", hist, cur) == 20
    assert f("f.mins_since_fail", hist, cur) == 25
    assert f("f.mins_since_reset", hist, cur) is MISSING
    assert f("f.dev_fail_30m", hist, cur) == 1


def test_mins_since_rounds_down():
    hist = [ev(1, "SIM_SWAP", 0, customer=CUSTOMER)]
    cur = transfer(2, 0, 10)
    cur["ts"] = "2026-12-10T22:01:59+06:00"
    assert f("f.mins_since_sim_swap", hist, cur) == 1


def test_latest_memo_semantics():
    hist = [transfer(1, 0, 10, memo="old memo"), transfer(2, 1, 10)]  # latest has no memo
    assert f("f.last_memo", hist, transfer(3, 2, 10)) is MISSING
    hist2 = [transfer(1, 0, 10), cashout(2, 1, 10, memo="cash memo")]
    assert f("f.last_out_memo", hist2, transfer(3, 2, 10)) == "cash memo"
    assert f("f.last_memo", hist2, transfer(3, 2, 10)) is MISSING


def test_distinct_type_separation_and_payee_features():
    a = transfer(1, 0, 10, account="A-1", cp="A-9")
    b = transfer(2, 1, 10, account="A-2", cp="A-9", customer=CUSTOMER2)
    cur = transfer(3, 2, 10, account="A-3", cp="A-9")
    assert f("f.senders_15m", [a, b], cur) == 3
    assert f("f.payers_60m", [a, b], cur) == 2
    assert f("f.cp_senders_30m", [a, b], transfer(3, 2, 10, account="A-1", cp="A-9")) == 2


def test_cust_amt_skips_logins_and_new_sum():
    hist = [login(1, 0), transfer(2, 1, 500, first_seen=None), transfer(3, 2, 700, first_seen="2026-01-01")]
    cur = transfer(4, 3, 10)
    assert f("f.cust_amt_60m", hist, cur) == 1200
    assert f("f.out_new_sum_90m", hist, cur) == 500


def test_builtins():
    cur = transfer(1, 0, 15000, first_seen="2026-12-01")
    assert f("txn.hour", [], cur) == 22
    assert f("txn.geo_is_home", [], cur) is False
    assert f("txn.amount_pct_of_monthly_avg", [], cur) == 50
    assert f("counterparty.is_new", [], cur) is False
    assert f("counterparty.first_seen_days", [], cur) == 9
    assert f("account.balance", [], cur, balance=777) == 777
    assert f("counterparty.confirmed_fraud", [], cur, fraud={"X-9"}) is True
    assert f("txn.geo_is_home", [], card(1, 0, 10)) is MISSING
    assert f("counterparty.is_new", [], card(1, 0, 10)) is MISSING
    zero = {**CUSTOMER, "avg_monthly_out": 0}
    assert f("txn.amount_pct_of_monthly_avg", [], transfer(1, 0, 7, customer=zero)) == 700


def test_mins_since_beneficiary_add():
    add = ev(1, "BENEFICIARY_ADD", 0, customer=CUSTOMER, beneficiary={"account_id": "X-9", "bank": "B", "name": "N"})
    other = ev(2, "BENEFICIARY_ADD", 5, customer=CUSTOMER, beneficiary={"account_id": "X-1", "bank": "B", "name": "N"})
    assert f("counterparty.mins_since_beneficiary_add", [add, other], transfer(3, 12, 10)) == 12
    assert f("counterparty.mins_since_beneficiary_add", [other], transfer(3, 12, 10)) is MISSING
