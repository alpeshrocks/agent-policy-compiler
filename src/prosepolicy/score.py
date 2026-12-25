"""How far the compiled rules are from the reference rules, sentence by sentence and by request."""

import random
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from math import sqrt
from typing import Any

from . import patterns, run, smt
from .engine import decide
from .library import (
    build_policy,
    load_domain,
    load_reference,
    load_sentences,
    number_rules,
    read_rows,
    reference_policy,
)
from .model import Domain, Effect, Policy, ReferenceEntry, Request, Rule, Translation
from .text import describe

A, N, D = Effect.ALLOW, Effect.NEEDS_APPROVAL, Effect.DENY
ERRORS: dict[tuple[Effect, Effect], str] = {
    (D, A): "wrongly_allowed",
    (N, A): "wrongly_allowed",
    (D, N): "approval_not_denied",
    (A, D): "wrongly_denied",
    (N, D): "wrongly_denied",
    (A, N): "approval_not_allowed",
}


def wilson(k: int, n: int) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    z, p = 1.96, k / n
    mid, half = p + z * z / (2 * n), z * sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (mid - half) / (1 + z * z / n)), min(1.0, (mid + half) / (1 + z * z / n))


def is_right(domain: Domain, entry: ReferenceEntry, t: Translation) -> bool:
    if entry.status == "cannot_enforce" or t.status != "rules":
        return entry.status == t.status
    return any(smt.same_meaning(domain, t.rules, a) for a in entry.accepted)


def in_context(domain: Domain, reference: Policy, t: Translation) -> dict[str, Request]:
    """Swap one compiled sentence into the reference policy and ask which decisions change."""
    others = [r for r in reference.rules if r.sentence != t.sentence]
    swapped = build_policy(domain, [t])
    mixed = Policy(
        domain=domain.name, rules=[*others, *number_rules(t.sentence, t.rules)], holds=swapped.holds
    )
    return smt.drift(domain, reference, mixed)


def score_sentences(policy: str, translations: list[Translation]) -> list[dict[str, Any]]:
    domain, reference = load_domain(policy), reference_policy(policy)
    entries = {e.sentence: e for e in load_reference(policy)}
    out = []
    for t in translations:
        entry = entries[t.sentence]
        right = is_right(domain, entry, t)
        changes = {} if right else in_context(domain, reference, t)
        loose = "wrongly_allowed" in changes
        softer = "sent_to_approval_not_denied" in changes
        strict = bool(changes.keys() & {"wrongly_denied", "sent_to_approval_not_allowed"})
        kind = "right" if right else "no decision changes"
        if loose or softer or strict:
            kind = (
                "too loose"
                if loose
                else "too strict"
                if not softer
                else "asks a person, not denied"
            )
        wanted = {r.approver for r in (entry.accepted[0] if entry.accepted else [])}
        out.append(
            {
                "policy": policy,
                "sentence": t.sentence,
                "text": t.text,
                "status": t.status,
                "why": t.why,
                "reading": t.reading,
                "rules": [describe(r) for r in t.rules],
                "reference_status": entry.status,
                "reference_why": entry.why,
                "reference": [describe(r) for r in (entry.accepted or [[]])[0]],
                "right": right,
                "kind": kind,
                "also_too_strict": loose and strict,
                "examples": changes,
                "approver_right": {r.approver for r in t.rules} == wanted if right else None,
                "attempts": t.attempts,
            }
        )
    return out


def count_decisions(rows: Sequence[tuple[str, Effect, Effect | None]]) -> dict[str, Any]:
    """rows are (origin, expected, got). An unreadable answer counts as a denial."""
    c: Counter[str] = Counter()
    for _, want, got in rows:
        c[ERRORS.get((want, got or D), "right")] += 1
    not_allowed = sum(w != A for _, w, _ in rows)
    not_denied = sum(w != D for _, w, _ in rows)
    return {
        "requests": len(rows),
        "right": c["right"],
        "wrongly_allowed": c["wrongly_allowed"],
        "should_not_be_allowed": not_allowed,
        "wrongly_allowed_95": _cluster(rows, "wrongly_allowed", A),
        "approval_not_denied": c["approval_not_denied"],
        "wrongly_denied": c["wrongly_denied"],
        "should_not_be_denied": not_denied,
        "wrongly_denied_95": _cluster(rows, "wrongly_denied", D),
        "approval_not_allowed": c["approval_not_allowed"],
        "allowed_correctly": sum(w == A and g == A for _, w, g in rows),
        "should_be_allowed": len(rows) - not_allowed,
    }


def _cluster(
    rows: Sequence[tuple[str, Effect, Effect | None]], error: str, exempt: Effect
) -> tuple[float, float]:
    """Requests made from one sentence stand or fall together, so resample whole sentences."""
    groups: dict[str, list[int]] = defaultdict(list)
    for origin, want, got in rows:
        if want != exempt:
            groups[origin].append(ERRORS.get((want, got or D)) == error)
    pool, rng = list(groups.values()), random.Random(7)  # noqa: S311
    if not pool:
        return 0.0, 1.0
    share = sum(map(sum, pool)) / sum(map(len, pool))
    if share in (0, 1):
        # Resampling cannot widen a clean sweep, so fall back to one trial per sentence.
        low, high = wilson(round(share) * len(pool), len(pool))
        return round(low, 4), round(high, 4)
    rates = []
    for _ in range(2000):
        pick = rng.choices(pool, k=len(pool))
        rates.append(sum(map(sum, pick)) / sum(map(len, pick)))
    rates.sort()
    return round(rates[50], 4), round(rates[1949], 4)


def two_key(first: Effect, second: Effect) -> Effect:
    """Two translators must agree. If they differ, a person decides."""
    return first if first == second else N


def _without_repair(t: Translation) -> Translation:
    """What the policy would hold if a failed first answer went straight to a person."""
    if t.attempts == 1:
        return t
    return t.model_copy(update={"status": "failed", "rules": [], "why": None})


def deciders(
    policy: str, translations: list[Translation]
) -> dict[str, Callable[[Request], Effect | None]]:
    domain = load_domain(policy)
    parsed = [patterns.translate(domain, s) for s in load_sentences(policy)]
    compiled = build_policy(domain, translations)
    careful = build_policy(domain, translations, hold_unenforceable=True)
    simple = build_policy(domain, parsed)
    first_only = build_policy(domain, [_without_repair(t) for t in translations])

    def by(p: Policy) -> Callable[[Request], Effect | None]:
        return lambda r: decide(domain, p, r).effect

    return {
        "compiled": by(compiled),
        "compiled, unenforceable sentences on hold": by(careful),
        "compiled, first answers only": by(first_only),
        "pattern parser": by(simple),
        "compiled and parser must agree": lambda r: two_key(
            decide(domain, compiled, r).effect, decide(domain, simple, r).effect
        ),
        "deny everything": lambda r: D,
    }


def score_requests(model: str, policies: Sequence[str]) -> dict[str, Any]:
    """Every method on every request, and again on the smaller set the judge answered."""
    full: dict[str, list[tuple[str, Effect, Effect | None]]] = defaultdict(list)
    small: dict[str, list[tuple[str, Effect, Effect | None]]] = defaultdict(list)
    for policy in policies:
        methods = deciders(policy, run.load_translations(model, policy))
        judged = {
            str(r["id"]): r["decision"] for r in read_rows(run.raw_path("judge", model, policy))
        }
        for row in run.load_requests(policy):
            origin, want = f"{policy}-{row['origin']}", Effect(row["expected"])
            got = {name: f(row["request"]) for name, f in methods.items()}
            for name, effect in got.items():
                full[name].append((origin, want, effect))
            if row["id"] in judged:
                answer = judged[row["id"]]
                got["model judges each request"] = Effect(str(answer)) if answer else None
                for name, effect in got.items():
                    small[name].append((origin, want, effect))
    return {
        "all": {k: count_decisions(v) for k, v in full.items()},
        "judged": {k: count_decisions(v) for k, v in small.items()},
    }


def score_agreement(policy: str, scored: list[dict[str, Any]], ts: list[Translation]) -> list[bool]:
    """For each sentence, whether the pattern parser reached the same meaning."""
    domain = load_domain(policy)
    parsed = {s.number: patterns.translate(domain, s) for s in load_sentences(policy)}
    entries = {e.sentence: e for e in load_reference(policy)}
    out = []
    for t, row in zip(ts, scored, strict=True):
        other = parsed[t.sentence]
        same = t.status == other.status and smt.same_meaning(domain, t.rules, other.rules)
        row["parser_agrees"] = same
        row["parser_right"] = is_right(domain, entries[t.sentence], other)
        row["parser"] = [describe(r) for r in other.rules]
        out.append(same)
    return out


def blame(
    policies: Mapping[str, list[Translation]], scored: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Correct one wrong sentence at a time and count the wrongly allowed requests that go away."""
    out = []
    for row in scored:
        if row["right"]:
            continue
        policy, number = row["policy"], row["sentence"]
        domain = load_domain(policy)
        entry = next(e for e in load_reference(policy) if e.sentence == number)
        fixed = [
            Translation(
                sentence=number,
                text=t.text,
                status=entry.status,
                why=entry.why,
                rules=entry.accepted[0] if entry.accepted else [],
            )
            if t.sentence == number
            else t
            for t in policies[policy]
        ]
        before, after = (_allowed_wrongly(domain, policy, ts) for ts in (policies[policy], fixed))
        out.append({"policy": policy, "sentence": number, "before": before, "after": after})
    return out


def _allowed_wrongly(domain: Domain, policy: str, translations: list[Translation]) -> int:
    built = build_policy(domain, translations)
    return sum(
        r["expected"] != A and decide(domain, built, r["request"]).effect == A
        for r in run.load_requests(policy)
    )


def _movement(domain: Domain, before: list[Rule], after: list[Rule]) -> list[str]:
    return [smt.compare_regions(domain, before, after, e) for e in Effect]


def score_mutations(
    before: Callable[[str, int], Translation], after: Callable[[dict[str, Any]], Translation]
) -> list[dict[str, Any]]:
    out = []
    for m in run.load_mutations():
        policy, number = m["policy"], m["sentence"]
        domain = load_domain(policy)
        entry = next(e for e in load_reference(policy) if e.sentence == number)
        wanted = ReferenceEntry(sentence=number, status="rules", accepted=m["accepted"])
        old, new = before(policy, number), after(m)
        expected = _movement(domain, entry.accepted[0], wanted.accepted[0])
        moved = _movement(domain, old.rules, new.rules)
        out.append(
            {
                "id": m["id"],
                "kind": m["kind"],
                "text": m["text"],
                "status": new.status,
                "rules": [describe(r) for r in new.rules],
                "reference": [describe(r) for r in wanted.accepted[0]],
                "right": is_right(domain, wanted, new),
                "original_right": is_right(domain, entry, old),
                "right_way": moved == expected,
                "ignored": set(moved) == {"same"},
            }
        )
    return out


def score_checks(policy: str, translations: list[Translation]) -> dict[str, Any]:
    """Which problems in the reference rules also show up when checking the compiled rules."""
    domain = load_domain(policy)
    kinds = ("conflict", "unreachable", "gap")
    in_reference = smt.check(domain, reference_policy(policy))
    in_compiled = smt.check(domain, build_policy(domain, translations))
    real = {(f.kind, f.about) for f in in_reference if f.kind in kinds}
    found = {(f.kind, f.about) for f in in_compiled if f.kind in kinds}
    return {
        "real": sorted(map(list, real)),
        "found": sorted(map(list, real & found)),
        "missed": sorted(map(list, real - found)),
        "caused_by_translation": sorted(map(list, found - real)),
        "findings": [
            {
                "kind": f.kind,
                "about": f.about,
                "text": f.text,
                "example": f.example,
                "outcome": f.outcome,
            }
            for f in in_compiled
        ],
    }
