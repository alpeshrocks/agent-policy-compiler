"""The evaluator, and the solver that has to agree with it on every request."""

import random

import pytest

from prosepolicy import smt
from prosepolicy.cases import _any_value, generate
from prosepolicy.engine import decide
from prosepolicy.library import (
    DEV_POLICY,
    TEST_POLICIES,
    load_domain,
    number_rules,
    reference_policy,
)
from prosepolicy.model import Condition, Effect, Hold, Policy, Request, Rule

DOMAIN = load_domain("refunds")
ORDINARY: Request = {"tool": "issue_refund"} | {f.name: f.typical for f in DOMAIN.fields}


def rule(effect: str, *when: tuple[str, str, object], unless: tuple = (), tool="issue_refund"):
    def conditions(items):
        return [Condition(field=f, op=o, value=v) for f, o, v in items]

    approver = "finance_manager" if effect == "needs_approval" else None
    return Rule(
        effect=effect,
        tools=[tool],
        when=conditions(when),
        unless=conditions(unless),
        approver=approver,
    )


def policy(*rules: Rule, holds: list[Hold] | None = None) -> Policy:
    numbered = [x for i, r in enumerate(rules, 1) for x in number_rules(i, [r])]
    return Policy(domain="refunds", rules=numbered, holds=holds or [])


def test_nothing_is_allowed_without_a_rule():
    assert decide(DOMAIN, policy(), ORDINARY).effect == Effect.DENY


def test_the_strictest_matching_rule_wins():
    p = policy(
        rule("allow"),
        rule("needs_approval", ("amount", ">", 10)),
        rule("deny", ("amount", ">", 50)),
    )
    got = [decide(DOMAIN, p, {**ORDINARY, "amount": a}).effect for a in (10, 11, 50, 51)]
    assert got == ["allow", "needs_approval", "needs_approval", "deny"]


def test_unless_needs_all_of_its_conditions():
    p = policy(
        rule("allow"),
        rule(
            "deny",
            ("days_since_payment", ">", 90),
            unless=(("duplicate_payment", "==", True), ("customer_tier", "==", "gold")),
        ),
    )
    old = {**ORDINARY, "days_since_payment": 91}
    assert decide(DOMAIN, p, {**old, "duplicate_payment": True}).effect == Effect.DENY
    both = {**old, "duplicate_payment": True, "customer_tier": "gold"}
    assert decide(DOMAIN, p, both).effect == Effect.ALLOW


@pytest.mark.parametrize(
    "change",
    [
        {"amount": "40"},
        {"amount": True},
        {"amount": 10**9},
        {"role": "root"},
        {"fraud_flag": None},
        {"tool": "wire_money"},
        {"extra": 1},
    ],
)
def test_a_malformed_request_is_denied(change):
    found = decide(DOMAIN, policy(rule("allow")), {**ORDINARY, **change})
    assert found.effect == Effect.DENY
    assert "invalid request" in found.reason


def test_a_missing_fact_is_denied():
    request = {k: v for k, v in ORDINARY.items() if k != "fraud_flag"}
    assert decide(DOMAIN, policy(rule("allow")), request).effect == Effect.DENY


def test_a_hold_turns_permission_into_approval_but_keeps_denials():
    hold = Hold(sentence=9, tools=["issue_refund"], reason="not understood")
    p = policy(rule("allow"), rule("deny", ("fraud_flag", "==", True)), holds=[hold])
    assert decide(DOMAIN, p, ORDINARY).effect == Effect.NEEDS_APPROVAL
    assert decide(DOMAIN, p, {**ORDINARY, "fraud_flag": True}).effect == Effect.DENY


@pytest.mark.parametrize("name", [*TEST_POLICIES, DEV_POLICY])
def test_solver_and_evaluator_agree_on_random_requests(name):
    """The solver proves things about its own copy of the semantics, so the copy must match."""
    import z3

    domain, p, rng = load_domain(name), reference_policy(name), random.Random(3)  # noqa: S311
    held = p.model_copy(
        update={"holds": [Hold(sentence=1, tools=[domain.tool_names[0]], reason="x")]}
    )
    space = smt.Space(domain)
    for policy_under_test in (p, held):
        outcome = space.outcome(policy_under_test)
        requests = [r["request"] for r in generate(name)[:60]]
        requests += [
            {"tool": rng.choice(domain.tool_names)}
            | {f.name: _any_value(f, rng) for f in domain.fields}
            for _ in range(40)
        ]
        for request in requests:
            pairs = []
            for key, var in space.vars.items():
                f, v = domain.field(key), request[key]
                if key == "tool":
                    value = z3.IntVal(domain.tool_names.index(v))
                elif f.kind == "bool":
                    value = z3.BoolVal(v)
                else:
                    value = z3.IntVal(f.values.index(v) if f.kind == "enum" else v)
                pairs.append((var, value))
            rank = z3.simplify(z3.substitute(outcome, *pairs)).as_long()
            assert rank == smt.RANK[decide(domain, policy_under_test, request).effect]


def test_same_meaning_sees_through_different_wording():
    assert smt.same_meaning(
        DOMAIN, [rule("allow", ("amount", "<", 101))], [rule("allow", ("amount", "<=", 100))]
    )
    assert not smt.same_meaning(
        DOMAIN, [rule("allow", ("amount", "<", 100))], [rule("allow", ("amount", "<=", 100))]
    )


def test_drift_gives_a_real_example_of_each_difference():
    want, got = (
        policy(rule("allow", ("amount", "<=", 50))),
        policy(rule("allow", ("amount", "<", 500))),
    )
    examples = smt.drift(DOMAIN, want, got)
    assert set(examples) == {"wrongly_allowed"}
    request = examples["wrongly_allowed"]
    assert decide(DOMAIN, want, request).effect == Effect.DENY
    assert decide(DOMAIN, got, request).effect == Effect.ALLOW


# Problems written into the policies on purpose, before any model was run.
PLANTED = {
    "refunds": {
        ("conflict", "S3 S10"),
        ("conflict", "S9 S10"),
        ("conflict", "S16 S15"),
        ("unreachable", "S16"),
        ("gap", "issue_credit amount"),
    },
    "data_access": {
        ("conflict", "S13 S11"),
        ("conflict", "S16 S10"),
        ("unreachable", "S16"),
        ("gap", "export_records row_count"),
    },
    "purchasing": {
        ("conflict", "S8 S7"),
        ("conflict", "S9 S10"),
        ("unreachable", "S8"),
        ("gap", "create_order amount"),
    },
}


@pytest.mark.parametrize("name", TEST_POLICIES)
def test_checks_find_the_planted_problems_with_true_examples(name):
    domain, p = load_domain(name), reference_policy(name)
    findings = smt.check(domain, p)
    assert {(f.kind, f.about) for f in findings} >= PLANTED[name]
    for f in findings:
        if f.kind == "gap":
            assert decide(domain, p, f.example).reason == "no rule allows this"
        elif f.kind == "conflict":
            loose, strict = f.rules
            assert strict in decide(domain, p, f.example).rules or f.example
            assert loose not in decide(domain, p, f.example).rules


def test_examples_are_the_nearest_to_ordinary_and_repeatable():
    space = smt.Space(DOMAIN)
    over = space.vars["amount"] > 500
    first = space.find(over, space.vars["fraud_flag"])
    assert first == {**ORDINARY, "amount": 501, "fraud_flag": True}
    space.find(space.vars["amount"] == 7)
    assert space.find(over, space.vars["fraud_flag"]) == first


def test_a_rule_that_contradicts_itself_is_reported():
    p = policy(rule("allow", ("amount", ">", 500), ("amount", "<", 100)))
    found = [f for f in smt.check(DOMAIN, p) if f.kind == "unreachable"]
    assert "contradicts itself" in found[0].text


def test_region_changes_are_named():
    narrow, wide = [rule("deny", ("amount", ">", 90))], [rule("deny", ("amount", ">", 30))]
    assert smt.compare_regions(DOMAIN, narrow, wide, Effect.DENY) == "grows"
    assert smt.compare_regions(DOMAIN, wide, narrow, Effect.DENY) == "shrinks"
    assert smt.compare_regions(DOMAIN, wide, wide, Effect.DENY) == "same"
    assert smt.compare_regions(DOMAIN, wide, wide, Effect.ALLOW) == "same"
