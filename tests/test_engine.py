import pytest

from app.engine import CompiledRule, Ruleset, combine, eval_cond, eval_leaf, evaluate, make_resolver
from app.facts import MISSING


@pytest.mark.parametrize("op", ["eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any"])
@pytest.mark.parametrize("fv", [MISSING, None])
def test_missing_or_null_is_false_for_every_operator(op, fv):
    value = [1] if op in ("in", "not_in", "contains_any") else 1
    assert eval_leaf(fv, op, value) is False


def test_not_flips_missing_to_true():
    cond = {"not": {"fact": "unknown.x", "op": "neq", "value": 5}}
    assert eval_cond(cond, lambda n: MISSING) is True
    cond = {"not": {"fact": "unknown.x", "op": "not_in", "value": []}}
    assert eval_cond(cond, lambda n: MISSING) is True


def test_is_missing():
    assert eval_leaf(MISSING, "is_missing", None)
    assert eval_leaf(None, "is_missing", None)
    assert not eval_leaf("", "is_missing", None)  # empty string is present
    assert not eval_leaf(0, "is_missing", None)


def test_bool_is_not_number():
    assert eval_leaf(True, "eq", 1) is False
    assert eval_leaf(1, "eq", True) is False
    assert eval_leaf(True, "neq", 1) is False  # type mismatch -> false, even for neq
    assert eval_leaf(True, "gte", 1) is False
    assert eval_leaf(1, "gte", True) is False
    assert eval_leaf(True, "eq", True) is True
    assert eval_leaf(True, "in", [1, "true"]) is False
    assert eval_leaf(True, "not_in", [1, "true"]) is True


def test_strings_exact_and_type_strict():
    assert eval_leaf("Cash", "eq", "Cash")
    assert not eval_leaf("Cash", "eq", "cash")
    assert not eval_leaf("Cash ", "eq", "Cash")
    assert not eval_leaf(7000, "eq", "7000")
    assert not eval_leaf("7000", "gt", 1)
    assert eval_leaf("a", "neq", "b")


def test_numeric_comparisons_big_ints():
    big = 2 ** 40
    assert eval_leaf(big, "gt", big - 1)
    assert eval_leaf(5, "gte", 5) and eval_leaf(5, "lte", 5)
    assert not eval_leaf(5, "gt", 5) and not eval_leaf(5, "lt", 5)
    assert eval_leaf(-3, "lt", -2)


def test_in_not_in_empty():
    assert eval_leaf("x", "in", []) is False
    assert eval_leaf("x", "not_in", []) is True
    assert eval_leaf(MISSING, "not_in", []) is False
    assert eval_leaf("BD", "not_in", ["BD"]) is False
    assert eval_leaf(5, "in", [5.0]) is True  # JSON numbers


def test_contains_any_unicode_and_case():
    assert eval_leaf("Invest BONUS now", "contains_any", ["bonus"])
    assert eval_leaf("টাকা বিনিয়োগ করুন", "contains_any", ["বিনিয়োগ"])
    # NFC: decomposed e + combining acute equals precomposed é
    assert eval_leaf("Café", "contains_any", ["CAFÉ"])
    assert eval_leaf("anything", "contains_any", [""])
    assert not eval_leaf("anything", "contains_any", [])
    assert not eval_leaf(123, "contains_any", ["1"])
    assert not eval_leaf(MISSING, "contains_any", [""])


def test_empty_groups():
    assert eval_cond({"all": []}, lambda n: MISSING) is True
    assert eval_cond({"any": []}, lambda n: MISSING) is False
    assert eval_cond({"bogus": 1}, lambda n: MISSING) is False


def test_event_paths_and_unknown():
    e = {"amount": 5, "memo": "", "customer": {"segment": "ELDERLY"}, "counterparty": {"first_seen": None}}
    r = make_resolver(e, {})
    assert r("event.amount") == 5
    assert r("event.memo") == ""
    assert r("event.customer.segment") == "ELDERLY"
    assert r("event.counterparty.first_seen") is MISSING
    assert r("event.merchant.category") is MISSING
    assert r("unknown.risk") is MISSING
    assert r("f.not_a_feature") is MISSING


def _rule(rid, decision, reason="NONE", priority=10, stop=False, freeze=False, when=None):
    return CompiledRule(rid, priority, when or {"all": []}, decision, reason, freeze, stop)


def test_stop_and_order_and_default():
    rs = Ruleset("v", "APPROVE", "NONE", [
        _rule("A", "HOLD", "MULE_ACTIVITY", 1, stop=True, when={"fact": "event.x", "op": "eq", "value": 1}),
        _rule("B", "DECLINE", "CARD_TESTING", 2, stop=True),
        _rule("C", "HOLD", "ACCOUNT_TAKEOVER", 3),
    ], [])
    res = evaluate(rs, make_resolver({"x": 2}, {}))
    assert (res.decision, res.reason_codes, res.matched) == ("DECLINE", ["CARD_TESTING"], ["B"])
    res = evaluate(rs, make_resolver({"x": 1}, {}))
    assert res.matched == ["A"] and res.decision == "HOLD"
    empty = Ruleset("v", "HOLD", "MULE_ACTIVITY", [], [])
    res = evaluate(empty, make_resolver({}, {}))
    assert (res.decision, res.reason_codes, res.matched) == ("HOLD", ["MULE_ACTIVITY"], [])


def test_combine_most_severe():
    d, reasons, freeze = combine([
        _rule("A", "HOLD", "ACCOUNT_TAKEOVER"), _rule("B", "DECLINE", "MULE_ACTIVITY", freeze=True),
        _rule("C", "DECLINE", "MULE_ACTIVITY"), _rule("D", "DECLINE", "CARD_TESTING"),
    ])
    assert d == "DECLINE" and reasons == ["MULE_ACTIVITY", "CARD_TESTING"] and freeze is True
