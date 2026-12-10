"""Tests for app/evaluator.py (Rule Language §1.2-1.4)."""
from app import evaluator
from app.evaluator import RuleResult, eval_condition, leaf_facts, run_rules
from app.model import CompiledRule, CompiledRuleset


def R(d):
    """resolve() over a plain dict: missing keys are None."""
    return d.get


def leaf(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


ALWAYS = {"all": []}
NEVER = {"any": []}


def rule(id, priority=10, decision="HOLD", reason="NONE", *, when=ALWAYS,
         enabled=True, freeze=False, stop=False):
    return CompiledRule(id=id, priority=priority, enabled=enabled, when=when,
                        decision=decision, reason=reason, freeze=freeze, stop=stop)


def ruleset(*rules, default=("APPROVE", "NONE")):
    return CompiledRuleset(version="T", default_decision=default[0],
                           default_reason=default[1], rules=tuple(rules))


# Rule Language §1.7, ruleset R-2 as compiled rules.
ATO_02_WHEN = {"all": [
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
    {"fact": "counterparty.is_new", "op": "eq", "value": True},
    {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
             {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}
ATO_03_WHEN = {"all": [
    {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}


def r2_ruleset():
    return CompiledRuleset(
        version="R-2", default_decision="APPROVE", default_reason="NONE",
        rules=(
            CompiledRule(id="R-ATO-02", priority=10, enabled=True, when=ATO_02_WHEN,
                         decision="DECLINE", reason="ACCOUNT_TAKEOVER",
                         freeze=True, stop=True),
            CompiledRule(id="R-ATO-03", priority=20, enabled=True, when=ATO_03_WHEN,
                         decision="HOLD", reason="ACCOUNT_TAKEOVER",
                         freeze=False, stop=False),
        ))


# ---- leaves -----------------------------------------------------------------

def test_type_strict_eq():
    cond = {"fact": "counterparty.is_new", "op": "eq", "value": 1}
    assert eval_condition(cond, R({"counterparty.is_new": True})) is False


def test_eq_neq_same_type_only():
    f = R({"a": 7, "s": "Cash", "b": False})
    assert eval_condition(leaf("a", "eq", 7), f) is True
    assert eval_condition(leaf("a", "neq", 8), f) is True
    assert eval_condition(leaf("a", "eq", "7"), f) is False
    assert eval_condition(leaf("a", "neq", "7"), f) is False
    assert eval_condition(leaf("s", "eq", "Cash"), f) is True
    assert eval_condition(leaf("s", "eq", "cash"), f) is False   # case-sensitive
    assert eval_condition(leaf("s", "eq", "Cash "), f) is False  # no trimming
    assert eval_condition(leaf("b", "eq", 0), f) is False        # bool is not int
    assert eval_condition(leaf("b", "neq", 0), f) is False
    assert eval_condition(leaf("b", "eq", False), f) is True


def test_missing():
    neq = {"fact": "merchant.category", "op": "neq", "value": "GROCERY"}
    assert eval_condition(neq, R({})) is False
    assert eval_condition({"not": neq}, R({})) is True
    assert eval_condition(leaf("merchant.category", "is_missing"), R({})) is True
    assert eval_condition(leaf("x", "is_missing"), R({"x": 0})) is False


def test_missing_false_for_every_op():
    f = R({})
    for op, value in [("eq", 1), ("neq", 1), ("gt", 1), ("gte", 1), ("lt", 1),
                      ("lte", 1), ("in", [1]), ("not_in", [1]), ("not_in", []),
                      ("contains_any", [""])]:
        assert eval_condition(leaf("x", op, value), f) is False, op


def test_numeric():
    f = R({"amt": 50000, "flag": True, "s": "3"})
    assert eval_condition(leaf("amt", "gte", 50000), f) is True
    assert eval_condition(leaf("amt", "gt", 50000), f) is False
    assert eval_condition(leaf("flag", "gte", 1), f) is False
    assert eval_condition(leaf("s", "lt", 5), f) is False


def test_numeric_value_must_be_int_and_big_ints_work():
    big = 2 ** 40
    f = R({"amt": big})
    assert eval_condition(leaf("amt", "gt", big - 1), f) is True
    assert eval_condition(leaf("amt", "lte", big), f) is True
    assert eval_condition(leaf("amt", "lt", big), f) is False
    assert eval_condition(leaf("amt", "gte", True), f) is False
    assert eval_condition(leaf("amt", "gte", "1"), f) is False


def test_in_not_in():
    f = R({"x": "1"})
    assert eval_condition(leaf("x", "in", []), f) is False
    assert eval_condition(leaf("x", "not_in", []), f) is True
    assert eval_condition(leaf("x", "in", [1]), f) is False
    assert eval_condition(leaf("x", "not_in", [1]), f) is True


def test_in_strict_types_and_list_value():
    f = R({"b": True, "n": 1, "s": "BD"})
    assert eval_condition(leaf("b", "in", [1]), f) is False
    assert eval_condition(leaf("n", "in", [True]), f) is False
    assert eval_condition(leaf("n", "in", [2, 1]), f) is True
    assert eval_condition(leaf("s", "not_in", ["BD"]), f) is False
    assert eval_condition(leaf("s", "in", "BD"), f) is False      # value not a list
    assert eval_condition(leaf("s", "not_in", "XX"), f) is False  # value not a list


def test_contains_any():
    assert eval_condition(leaf("m", "contains_any", ["bonus"]), R({"m": "Invest BONUS"})) is True
    nfd = "café"   # e + combining acute
    nfc = "café"    # precomposed
    assert eval_condition(leaf("m", "contains_any", [nfc]), R({"m": nfd})) is True
    assert eval_condition(leaf("m", "contains_any", [nfd]), R({"m": nfc})) is True
    assert eval_condition(leaf("m", "contains_any", []), R({"m": "anything"})) is False
    assert eval_condition(leaf("m", "contains_any", [""]), R({"m": ""})) is True
    assert eval_condition(leaf("m", "contains_any", ["5"]), R({"m": 5})) is False


def test_contains_any_ignores_non_strings_and_bad_value():
    f = R({"m": "gift 5"})
    assert eval_condition(leaf("m", "contains_any", [5, None, "GIFT"]), f) is True
    assert eval_condition(leaf("m", "contains_any", [5]), f) is False
    assert eval_condition(leaf("m", "contains_any", "gift"), f) is False


def test_unknown_op_and_malformed_never_raise():
    f = R({"x": 1})
    assert eval_condition(leaf("x", "between", [0, 2]), f) is False
    assert eval_condition({"fact": "x"}, f) is False
    assert eval_condition({"fact": 5, "op": "eq", "value": 1}, f) is False
    assert eval_condition({}, f) is False
    assert eval_condition(None, f) is False
    assert eval_condition({"all": "nope"}, f) is False
    assert eval_condition({"any": [None]}, f) is False
    assert eval_condition({"all": [ALWAYS, 42]}, f) is False

    def boom(_name):
        raise RuntimeError("resolver failed")
    assert eval_condition(leaf("x", "eq", 1), boom) is False


# ---- groups -----------------------------------------------------------------

def test_groups():
    f = R({})
    assert eval_condition({"all": []}, f) is True
    assert eval_condition({"any": []}, f) is False
    assert eval_condition({"not": {"any": []}}, f) is True
    assert eval_condition({"all": [ALWAYS, NEVER]}, f) is False
    assert eval_condition({"any": [NEVER, ALWAYS]}, f) is True


# ---- leaf_facts ---------------------------------------------------------------

def test_leaf_facts():
    assert leaf_facts(ATO_02_WHEN) == [
        "f.mins_since_sim_swap", "counterparty.is_new", "event.amount", "f.out_count_10m"]


def test_leaf_facts_dedup_through_not_and_malformed():
    cond = {"any": [{"not": leaf("a", "eq", 1)}, leaf("b", "eq", 1),
                    {"all": [leaf("a", "gt", 0), None, {"all": "x"}]}]}
    assert leaf_facts(cond) == ["a", "b"]
    assert leaf_facts(None) == []


# ---- run_rules --------------------------------------------------------------

def test_order_and_stop():
    rs = ruleset(rule("B", 10, "HOLD"), rule("A", 10, "DECLINE", stop=True))
    res = run_rules(rs, R({}))
    assert res.matched_rules == ["A"]
    assert res.decision == "DECLINE"


def test_priority_before_id_and_codepoint_order():
    rs = ruleset(rule("a", 5), rule("B", 5), rule("A", 20), rule("Z", 1))
    assert run_rules(rs, R({})).matched_rules == ["Z", "B", "a", "A"]


def test_stop_rule_that_does_not_match_has_no_effect():
    rs = ruleset(rule("A", 1, "DECLINE", when=NEVER, stop=True), rule("B", 2, "HOLD"))
    assert run_rules(rs, R({})).matched_rules == ["B"]


def test_severity_combine():
    rs = ruleset(
        rule("R1", 10, "HOLD", "ACCOUNT_TAKEOVER"),
        rule("R2", 20, "DECLINE", "MULE_ACTIVITY"),
        rule("R3", 30, "APPROVE", "NONE"),
    )
    res = run_rules(rs, R({}))
    assert evaluator.COMBINE_MODE == "SEVERITY"
    assert res.decision == "DECLINE"
    assert res.reason_codes == ["MULE_ACTIVITY"]  # only the winning DECLINE rule's reason
    assert res.matched_rules == ["R1", "R2", "R3"]


def test_reasons_only_from_winning_decision():
    rs = ruleset(rule("R1", 10, "HOLD", "MULE_ACTIVITY"), rule("R2", 20, "DECLINE", "ACCOUNT_TAKEOVER"),
                 rule("R3", 30, "DECLINE", "CARD_TESTING"), rule("R4", 40, "APPROVE", "DORMANT_REACTIVATION"))
    res = run_rules(rs, R({}))
    assert res.decision == "DECLINE"
    assert res.reason_codes == ["ACCOUNT_TAKEOVER", "CARD_TESTING"]
    assert res.matched_rules == ["R1", "R2", "R3", "R4"]


def test_reasons_dedup_and_none_only():
    rs = ruleset(rule("A", 1, "HOLD", "CARD_TESTING"), rule("B", 2, "HOLD", "CARD_TESTING"))
    assert run_rules(rs, R({})).reason_codes == ["CARD_TESTING"]
    rs = ruleset(rule("A", 1, "APPROVE", "NONE"), rule("B", 2, "APPROVE", "NONE"))
    res = run_rules(rs, R({}))
    assert (res.decision, res.reason_codes) == ("APPROVE", ["NONE"])


def test_first_and_last_modes(monkeypatch):
    rs = ruleset(rule("A", 1, "HOLD", "CARD_TESTING"), rule("B", 2, "DECLINE", "MULE_ACTIVITY"),
                 rule("C", 3, "APPROVE", "NONE"))
    monkeypatch.setattr(evaluator, "COMBINE_MODE", "FIRST")
    assert run_rules(rs, R({})).decision == "HOLD"
    monkeypatch.setattr(evaluator, "COMBINE_MODE", "LAST")
    assert run_rules(rs, R({})).decision == "APPROVE"


def test_default():
    rs = ruleset(rule("A", 1, "DECLINE", when=NEVER), default=("HOLD", "CARD_TESTING"))
    res = run_rules(rs, R({}))
    assert (res.decision, res.reason_codes, res.matched_rules) == ("HOLD", ["CARD_TESTING"], [])
    assert res.freeze is False
    assert res == RuleResult("HOLD", ["CARD_TESTING"], [], False)


def test_empty_ruleset_gives_default():
    res = run_rules(ruleset(), R({}))
    assert res == RuleResult("APPROVE", ["NONE"], [], False)


def test_disabled_skipped():
    rs = ruleset(rule("A", 1, "DECLINE", "MULE_ACTIVITY", enabled=False, freeze=True, stop=True),
                 rule("B", 2, "HOLD", "CARD_TESTING"))
    res = run_rules(rs, R({}))
    assert res.matched_rules == ["B"]
    assert (res.decision, res.reason_codes, res.freeze) == ("HOLD", ["CARD_TESTING"], False)


def test_freeze_only_on_final_decline(monkeypatch):
    # A matched DECLINE rule with freeze: final DECLINE, freeze true.
    rs = ruleset(rule("A", 1, "DECLINE", "MULE_ACTIVITY"),
                 rule("B", 2, "DECLINE", "MULE_ACTIVITY", freeze=True))
    assert run_rules(rs, R({})).freeze is True
    # DECLINE rules without freeze: no freeze.
    rs = ruleset(rule("A", 1, "DECLINE", "MULE_ACTIVITY"))
    assert run_rules(rs, R({})).freeze is False
    # freeze on a non-DECLINE rule never freezes.
    rs = ruleset(rule("A", 1, "HOLD", "ACCOUNT_TAKEOVER", freeze=True))
    res = run_rules(rs, R({}))
    assert (res.decision, res.freeze) == ("HOLD", False)
    # Freezing DECLINE matched but the final decision is not DECLINE: no freeze.
    rs = ruleset(rule("A", 1, "DECLINE", "MULE_ACTIVITY", freeze=True),
                 rule("B", 2, "APPROVE", "NONE"))
    monkeypatch.setattr(evaluator, "COMBINE_MODE", "LAST")
    res = run_rules(rs, R({}))
    assert (res.decision, res.freeze) == ("APPROVE", False)


def test_rule_language_1_7_night0_seq6():
    facts = {"f.mins_since_sim_swap": 15, "counterparty.is_new": True,
             "f.out_count_10m": 0, "f.failed_logins_45m": 2, "event.amount": 15000}
    res = run_rules(r2_ruleset(), R(facts))
    assert res == RuleResult(decision="HOLD", reason_codes=["ACCOUNT_TAKEOVER"],
                             matched_rules=["R-ATO-03"], freeze=False)


def test_rule_language_1_7_ato02_stops_and_freezes():
    facts = {"f.mins_since_sim_swap": 15, "counterparty.is_new": True,
             "f.out_count_10m": 0, "f.failed_logins_45m": 2, "event.amount": 50000}
    res = run_rules(r2_ruleset(), R(facts))
    assert res == RuleResult(decision="DECLINE", reason_codes=["ACCOUNT_TAKEOVER"],
                             matched_rules=["R-ATO-02"], freeze=True)
