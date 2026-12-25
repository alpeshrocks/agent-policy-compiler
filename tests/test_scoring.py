"""The scorer itself: perfect answers must score perfectly, and planted faults must show."""

import json

import pytest

from prosepolicy import report, run
from prosepolicy.library import TEST_POLICIES, append_row, load_reference, load_sentences
from prosepolicy.model import Translation

LOG = {"reply": "", "errors": [], "prompt_tokens": 1, "output_tokens": 1, "seconds": 1.0}


def store(kind: str, policy: str, key: str, t: Translation) -> None:
    row = {
        "translation": t.model_dump(mode="json"),
        "log": [LOG],
        "load": 1.0,
        "at": "",
        "prompt": "",
    }
    append_row(run.raw_path(kind, "fake", policy), {"id": key, **row})


@pytest.fixture
def perfect(tmp_path, monkeypatch):
    """Pretend the model answered exactly as the reference does."""
    monkeypatch.setattr(run, "RAW", tmp_path)

    def build(change=lambda policy, t: t):
        for policy in TEST_POLICIES:
            for s, e in zip(load_sentences(policy), load_reference(policy), strict=True):
                rules = e.accepted[0] if e.accepted else []
                t = Translation(
                    sentence=s.number, text=s.text, status=e.status, why=e.why, rules=rules
                )
                store("compile", policy, f"{policy}-{s.number}", change(policy, t))
        for m in run.load_mutations():
            t = Translation.model_validate(
                {
                    "sentence": m["sentence"],
                    "text": m["text"],
                    "status": "rules",
                    "rules": m["accepted"][0],
                }
            )
            store("mutations", "all", m["id"], t)
        return report.build("fake")

    return build


def test_reference_answers_score_perfectly(perfect):
    s = perfect()
    assert all(r["right"] and r["kind"] == "right" for r in s["sentences"])
    compiled = s["requests"]["all"]["compiled"]
    assert compiled["right"] == compiled["requests"]
    assert all(m["right"] and m["right_way"] and not m["ignored"] for m in s["mutations"])
    for c in s["checks"].values():
        assert c["missed"] == c["caused_by_translation"] == []
    assert s["requests"]["all"]["deny everything"]["wrongly_allowed"] == 0


def test_a_dropped_restriction_is_counted_as_too_loose(perfect):
    def drop(policy: str, t: Translation) -> Translation:
        if (policy, t.sentence) != ("refunds", 6):
            return t
        return t.model_copy(update={"status": "cannot_enforce", "why": "vague", "rules": []})

    s = perfect(drop)
    wrong = [r for r in s["sentences"] if not r["right"]]
    assert [(r["policy"], r["sentence"], r["kind"]) for r in wrong] == [("refunds", 6, "too loose")]
    assert wrong[0]["examples"]["wrongly_allowed"]["fraud_flag"] is True
    compiled = s["requests"]["all"]["compiled"]
    assert compiled["wrongly_allowed"] > 0
    assert compiled["wrongly_denied"] == 0
    held = s["requests"]["all"]["compiled, unenforceable sentences on hold"]
    assert held["wrongly_allowed"] == 0


def test_a_failed_permission_fails_closed(perfect):
    def fail(policy: str, t: Translation) -> Translation:
        if (policy, t.sentence) != ("refunds", 2):
            return t
        return t.model_copy(update={"status": "failed", "rules": [], "errors": ["x"]})

    s = perfect(fail)
    wrong = [r for r in s["sentences"] if not r["right"]]
    assert [r["kind"] for r in wrong] == ["too strict"]
    assert s["requests"]["all"]["compiled"]["wrongly_allowed"] == 0


def test_tables_and_pages_render_from_a_summary(perfect):
    s = perfect()
    text = report.results_page(s)
    assert "| All | 58 | 58 |" in text
    assert "Not yet run." in text, "the judge has no rows here"
    assert json.dumps(s)
