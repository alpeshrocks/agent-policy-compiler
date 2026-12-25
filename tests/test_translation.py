"""Compiler checks and repair, the pattern parser, and the test material."""

import json

import httpx
import pytest

from prosepolicy import cases, freeze, patterns, smt
from prosepolicy.compiler import MAX_REPAIRS, SCHEMA, compile_sentence
from prosepolicy.judge import judge_request
from prosepolicy.library import (
    DEV_POLICY,
    TEST_POLICIES,
    build_policy,
    load_domain,
    load_reference,
    load_sentences,
    parse_policy,
)
from prosepolicy.model import Rule, Sentence
from prosepolicy.ollama import Ollama, Replay
from prosepolicy.run import load_mutations, load_requests
from prosepolicy.text import describe, parse_rule
from prosepolicy.validate import grounding_errors, numbers_in, rule_errors

DOMAIN = load_domain("refunds")
SENTENCE = Sentence(number=2, section="", text="Support agents may issue refunds of up to $100.")


def answer(limit="amount <= 100", **changes) -> str:
    line = f"allow issue_refund when role == support_agent and {limit}"
    return json.dumps({"reading": "", "cannot_enforce": "no", "rules": [line]} | changes)


def test_a_good_answer_is_accepted_first_time():
    t, log = compile_sentence(Replay([answer()]), DOMAIN, SENTENCE)
    assert (t.status, t.attempts, len(log)) == ("rules", 1, 1)


def test_a_wrong_number_is_sent_back_and_repaired():
    t, log = compile_sentence(Replay([answer("amount <= 1000"), answer()]), DOMAIN, SENTENCE)
    assert (t.status, t.attempts) == ("rules", 2)
    assert "the number 1000 is not in the sentence" in log[0]["errors"]


@pytest.mark.parametrize(
    "bad",
    [
        "{",
        "[]",
        answer("amount <= lots"),
        answer("amount <= true"),
        answer("amount in 100"),
        answer("mood == 100"),
        answer("role == 100"),
        answer("fraud_flag == 100"),
        answer("a bit under 100"),
        answer(rules=[]),
        answer(rules=["permit issue_refund when amount <= 100"]),
        answer(rules=["allow wire_money when amount <= 100"]),
        answer(rules=["needs_approval issue_refund when amount <= 100"]),
        answer(cannot_enforce="vague"),
        answer(cannot_enforce="dunno", rules=[]),
    ],
)
def test_repair_is_bounded_and_then_fails_closed(bad):
    t, log = compile_sentence(Replay([bad] * 9), DOMAIN, SENTENCE)
    assert t.status == "failed"
    assert t.errors
    assert len(log) == MAX_REPAIRS + 1
    policy = build_policy(DOMAIN, [t])
    assert policy.rules == []
    assert policy.holds[0].tools == ["issue_refund"]


def test_unenforceable_sentences_are_listed_not_held_unless_asked():
    reply = answer(cannot_enforce="vague", rules=[])
    t, _ = compile_sentence(Replay([reply]), DOMAIN, SENTENCE)
    assert (t.status, t.why) == ("cannot_enforce", "vague")
    assert build_policy(DOMAIN, [t]).holds == []
    assert len(build_policy(DOMAIN, [t], hold_unenforceable=True).holds) == 1


def test_numbers_are_read_from_words_commas_and_clock_times():
    assert numbers_in("At least three quotes over $5,000 between 09:00 and 17:00") == {
        3,
        5000,
        9,
        17,
    }


def test_unused_and_invented_numbers_are_both_reported():
    rule = parse_rule(DOMAIN, "allow issue_refund when amount <= 50")
    assert len(grounding_errors(SENTENCE.text, [rule])) == 2


@pytest.mark.parametrize("name", [*TEST_POLICIES, DEV_POLICY])
def test_reference_rules_are_valid_and_cover_every_sentence(name):
    domain, sentences, reference = load_domain(name), load_sentences(name), load_reference(name)
    assert [s.number for s in sentences] == [e.sentence for e in reference]
    for s, e in zip(sentences, reference, strict=True):
        assert (e.status == "rules") == bool(e.accepted)
        for rules in e.accepted:
            assert not [x for r in rules for x in rule_errors(domain, r)]
            assert not grounding_errors(s.text, rules)


@pytest.mark.parametrize("name", [*TEST_POLICIES, DEV_POLICY])
def test_the_text_form_of_a_rule_loses_nothing(name):
    domain = load_domain(name)
    rules = [r for e in load_reference(name) for a in e.accepted for r in a]
    assert rules
    assert [parse_rule(domain, describe(r)) for r in rules] == rules


def test_edited_sentences_are_valid_and_really_differ():
    for m in load_mutations():
        domain = load_domain(m["policy"])
        entry = load_reference(m["policy"])[m["sentence"] - 1]
        rules = [Rule.model_validate(r) for r in m["accepted"][0]]
        assert not [x for r in rules for x in rule_errors(domain, r)]
        assert not grounding_errors(m["text"], rules)
        assert not smt.same_meaning(domain, entry.accepted[0], rules)


def test_the_test_material_has_not_changed_since_it_was_frozen():
    assert freeze.changed() == []
    assert freeze.changed_translators() == []


@pytest.mark.parametrize("name", TEST_POLICIES)
def test_requests_come_from_the_generator_and_sit_on_the_limits(name):
    rows = load_requests(name)
    assert rows == json.loads(json.dumps(cases.generate(name)))
    values = {v for r in rows for v in r["request"].values() if type(v) is int}
    limits = {
        c.value
        for e in load_reference(name)
        for r in (e.accepted[0] if e.accepted else [])
        for c in r.when
        if type(c.value) is int
    }
    assert limits
    assert all({n - 1, n, n + 1} & values for n in limits)
    assert {r["expected"] for r in rows} == {"allow", "deny", "needs_approval"}


def test_pattern_parser_on_the_development_policy():
    domain, right = load_domain(DEV_POLICY), 0
    for s, e in zip(load_sentences(DEV_POLICY), load_reference(DEV_POLICY), strict=True):
        t = patterns.translate(domain, s)
        assert not [x for r in t.rules for x in rule_errors(domain, r)]
        same = any(smt.same_meaning(domain, t.rules, a) for a in e.accepted)
        right += t.status == e.status and (same or e.status == "cannot_enforce")
    assert right == 10


def test_sentences_must_be_numbered_in_order():
    with pytest.raises(ValueError, match="numbered"):
        parse_policy("1. One.\n3. Three.")


def test_ollama_client_asks_for_repeatable_structured_output():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": answer()}, "eval_count": 5})

    client = httpx.Client(base_url="http://test", transport=httpx.MockTransport(handler))
    t, log = compile_sentence(Ollama("m", client=client), DOMAIN, SENTENCE)
    assert t.status == "rules"
    assert log[0]["output_tokens"] == 5
    assert seen["options"]["temperature"] == 0
    assert seen["format"] == SCHEMA


def test_an_unreadable_judgement_is_not_a_permission():
    request = load_requests("refunds")[0]["request"]
    effect, _ = judge_request(Replay(['{"reason":"cut of']), DOMAIN, [SENTENCE], request)
    assert effect is None
