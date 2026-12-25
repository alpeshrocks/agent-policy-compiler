"""Sign-off, the server, the page and the published numbers."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from prosepolicy import page, report
from prosepolicy.cli import DEFAULT_MODEL, build_parser
from prosepolicy.demo import main as demo
from prosepolicy.gate import SignOff, load_approved, make_server, sign_off
from prosepolicy.library import RESULTS, ROOT, build_policy, digest, load_domain, load_reference
from prosepolicy.model import Effect, Translation
from prosepolicy.score import count_decisions, two_key, wilson

DOMAIN = load_domain("refunds")
TRANSLATIONS = [
    Translation(sentence=e.sentence, text="refund", status="rules", rules=e.accepted[0])
    for e in load_reference("refunds")
    if e.accepted
]
DRAFT = build_policy(DOMAIN, TRANSLATIONS)
ORDINARY = {"tool": "issue_refund"} | {f.name: f.typical for f in DOMAIN.fields}


def review(**changes) -> SignOff:
    decisions = {t.sentence: True for t in TRANSLATIONS} | changes.pop("decisions", {})
    base = {"policy": "refunds", "digest": digest(DRAFT), "reviewer": "a reviewer"}
    return SignOff(**(base | changes), decisions=decisions)


def test_sign_off_is_tied_to_the_exact_rules():
    with pytest.raises(ValueError, match="different version"):
        sign_off(DOMAIN, DRAFT, TRANSLATIONS, review(digest="0"))
    with pytest.raises(ValueError, match="reviewer"):
        sign_off(DOMAIN, DRAFT, TRANSLATIONS, review(reviewer=" "))
    partial = SignOff(policy="refunds", digest=digest(DRAFT), reviewer="x", decisions={2: True})
    with pytest.raises(ValueError, match="no decision"):
        sign_off(DOMAIN, DRAFT, TRANSLATIONS, partial)


def test_rejecting_a_sentence_never_loosens_the_policy():
    approved = sign_off(DOMAIN, DRAFT, TRANSLATIONS, review(decisions={6: False, 2: False}))
    ids = {r.id for r in approved.policy.rules}
    assert "S6.1" in ids, "a rejected restriction stays in force"
    assert "S2.1" not in ids, "a rejected permission is dropped"
    assert {h.sentence for h in approved.policy.holds} == {2, 6}


def test_rules_edited_after_approval_are_refused(tmp_path):
    path = tmp_path / "approved.json"
    approved = sign_off(DOMAIN, DRAFT, TRANSLATIONS, review())
    path.write_text(approved.model_dump_json())
    assert load_approved(path) == approved
    path.write_text(path.read_text().replace('"value":100', '"value":999', 1))
    with pytest.raises(ValueError, match="changed after"):
        load_approved(path)


@pytest.fixture
def server():
    s = make_server(sign_off(DOMAIN, DRAFT, TRANSLATIONS, review()), 0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_address[1]}"
    s.shutdown()
    s.server_close()


def ask(url: str, body: bytes) -> dict:
    with urllib.request.urlopen(f"{url}/decide", body, timeout=5) as r:
        return json.loads(r.read())


def test_the_server_decides_and_names_the_rule(server):
    assert ask(server, json.dumps(ORDINARY).encode())["decision"] == "allow"
    big = ask(server, json.dumps({**ORDINARY, "amount": 501}).encode())
    assert (big["decision"], big["approver"]) == ("needs_approval", ["finance_manager"])
    assert ask(server, b'{"tool": "issue_refund"}')["decision"] == "deny"


def test_the_server_refuses_what_it_cannot_read(server):
    for body in (b"not json", b"[1]"):
        with pytest.raises(urllib.error.HTTPError) as e:
            ask(server, body)
        assert e.value.code == 400
        assert json.loads(e.value.read())["decision"] == "deny"


def test_the_page_escapes_text_and_marks_disagreement():
    t = Translation(sentence=2, text="<script>alert(1)</script>", status="failed", errors=["<b>"])
    out = page.render(DOMAIN, [t], [])
    assert "<script>alert(1)" not in out
    assert "&lt;b&gt;" in out
    assert "Needs a person" in out
    assert digest(build_policy(DOMAIN, [t])) in out


def test_error_counts_keep_the_two_directions_apart():
    a, n, d = Effect.ALLOW, Effect.NEEDS_APPROVAL, Effect.DENY
    got = count_decisions(
        [("x", d, a), ("x", n, a), ("x", d, n), ("y", a, d), ("y", a, n), ("y", a, None)]
    )
    assert (got["wrongly_allowed"], got["should_not_be_allowed"]) == (2, 3)
    assert (got["wrongly_denied"], got["should_not_be_denied"]) == (2, 4)
    assert (got["approval_not_denied"], got["approval_not_allowed"]) == (1, 1)
    assert two_key(a, d) == n


def test_wilson_interval():
    low, high = wilson(8, 10)
    assert (round(low, 3), round(high, 3)) == (0.490, 0.943)
    assert wilson(0, 0) == (0.0, 1.0)


def test_cli_knows_its_commands():
    args = build_parser().parse_args(["check", "refunds", "--source", "reference"])
    assert args.run(args) == 0


def test_demo_runs_offline(tmp_path):
    lines: list[str] = []
    demo(DEFAULT_MODEL, tmp_path, 0, lines.append)
    text = "\n".join(lines)
    assert "fraud_flag': True} -> deny" in text
    assert (tmp_path / "review.html").exists()


def test_published_numbers_match_the_raw_answers():
    """Rebuilds everything from results/raw, so a hand-edited number fails here."""
    summary = report.build(DEFAULT_MODEL)
    stored = json.loads((RESULTS / "summary.json").read_text())
    assert json.loads(json.dumps(summary)) == stored
    assert (RESULTS / "RESULTS.md").read_text() == report.results_page(summary)
    assert report.readme_block(summary) in (ROOT / "README.md").read_text()
