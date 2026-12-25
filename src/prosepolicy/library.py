"""Loading policies, domains and reference rules from disk."""

import hashlib
import json
import re
from collections.abc import Iterable
from pathlib import Path

from .model import Domain, Hold, Policy, ReferenceEntry, Rule, Sentence, SourcedRule, Translation

ROOT = Path(__file__).resolve().parents[2]
POLICIES = ROOT / "policies"
RESULTS = ROOT / "results"
TEST_POLICIES = ("refunds", "data_access", "purchasing")
DEV_POLICY = "dev_travel"


def load_domain(name: str) -> Domain:
    return Domain.model_validate_json((POLICIES / name / "domain.json").read_text())


def parse_policy(text: str) -> list[Sentence]:
    section, out = "", []
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
        elif m := re.match(r"(\d+)\.\s+(.+)", line):
            out.append(Sentence(number=int(m[1]), section=section, text=m[2].strip()))
    if [s.number for s in out] != list(range(1, len(out) + 1)):
        raise ValueError("sentences must be numbered 1, 2, 3 and so on")
    return out


def load_sentences(name: str) -> list[Sentence]:
    return parse_policy((POLICIES / name / "policy.md").read_text())


def load_reference(name: str) -> list[ReferenceEntry]:
    rows = json.loads((POLICIES / name / "reference.json").read_text())
    return [ReferenceEntry.model_validate(r) for r in rows]


def number_rules(sentence: int, rules: Iterable[Rule]) -> list[SourcedRule]:
    return [
        SourcedRule(id=f"S{sentence}.{i}", sentence=sentence, **r.model_dump())
        for i, r in enumerate(rules, 1)
    ]


def reference_policy(name: str) -> Policy:
    rules = [
        r
        for e in load_reference(name)
        if e.accepted
        for r in number_rules(e.sentence, e.accepted[0])
    ]
    return Policy(domain=name, rules=rules)


def mentioned_tools(domain: Domain, text: str) -> list[str]:
    """Tools a sentence could be about; all of them when it names none."""
    low = text.lower()
    hit = [t.name for t in domain.tools if any(re.search(rf"\b{w}\b", low) for w in t.words)]
    return hit or domain.tool_names


def build_policy(
    domain: Domain, translations: Iterable[Translation], *, hold_unenforceable: bool = False
) -> Policy:
    """Assemble one policy. A failed sentence always becomes a hold, never silence."""
    rules: list[SourcedRule] = []
    holds: list[Hold] = []
    for t in translations:
        if t.status == "rules":
            rules += number_rules(t.sentence, t.rules)
        elif t.status == "failed" or (hold_unenforceable and t.why != "background"):
            reason = "not understood" if t.status == "failed" else f"cannot be enforced ({t.why})"
            tools = mentioned_tools(domain, t.text)
            holds.append(Hold(sentence=t.sentence, tools=tools, reason=reason))
    return Policy(domain=domain.name, rules=rules, holds=holds)


def digest(policy: Policy) -> str:
    return hashlib.sha256(policy.model_dump_json().encode()).hexdigest()


def read_rows(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def append_row(path: Path, row: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(row) + "\n")
