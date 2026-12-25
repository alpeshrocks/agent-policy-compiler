"""Checks on a translated rule that need no model: types, names, and numbers that must be real."""

import re
from collections.abc import Iterable

from .model import Condition, Domain, Effect, FieldSpec, Rule

_WORDS = "two three four five six seven eight nine ten eleven twelve"
NUMBER_WORDS = {w: i for i, w in enumerate(_WORDS.split(), start=2)}
NUMBER_WORDS |= {"fifteen": 15, "twenty": 20, "thirty": 30, "sixty": 60, "ninety": 90}


def numbers_in(text: str) -> set[int]:
    """Whole numbers written in a sentence. Clock times count as their hour."""
    text = re.sub(r"\b(\d{1,2}):00\b", r"\1", text.lower())
    found = {int(m.replace(",", "")) for m in re.findall(r"\d[\d,]*", text)}
    return found | {n for w, n in NUMBER_WORDS.items() if re.search(rf"\b{w}\b", text)}


def _condition_errors(domain: Domain, c: Condition) -> list[str]:
    f = domain.field(c.field)
    if f is None:
        return [f"there is no field called {c.field}"]
    if c.op in ("in", "not_in"):
        if f.kind != "enum" or not isinstance(c.value, list) or not c.value:
            return [f"{c.field}: '{c.op}' needs a text field and a list of its values"]
        return [f"{c.field}: {v!r} is not one of {f.values}" for v in c.value if v not in f.values]
    if f.kind == "enum":
        if c.op not in ("==", "!="):
            return [f"{c.field}: '{c.op}' only works on numbers"]
        ok = isinstance(c.value, str) and c.value in f.values
        return [] if ok else [f"{c.field}: {c.value!r} is not one of {f.values}"]
    if f.kind == "bool":
        ok = isinstance(c.value, bool) and c.op in ("==", "!=")
        return [] if ok else [f"{c.field}: compare it to true or false with =="]
    return _number_errors(domain, f, c)


def _number_errors(domain: Domain, f: FieldSpec, c: Condition) -> list[str]:
    if isinstance(c.value, str):
        other = domain.field(c.value)
        if other is None or other.kind != "int" or other.name == f.name:
            return [f"{c.field}: {c.value!r} is not a number or another number field"]
        return []
    if isinstance(c.value, bool) or not isinstance(c.value, int):
        return [f"{c.field}: the value must be a whole number"]
    return []


def rule_errors(domain: Domain, rule: Rule) -> list[str]:
    errors = [f"there is no tool called {t}" for t in rule.tools if t not in domain.tool_names]
    for c in [*rule.when, *rule.unless]:
        errors += _condition_errors(domain, c)
    if rule.effect == Effect.NEEDS_APPROVAL and rule.approver not in domain.approvers:
        errors.append(f"needs_approval must name an approver from {domain.approvers}")
    if rule.effect != Effect.NEEDS_APPROVAL and rule.approver is not None:
        errors.append("only needs_approval rules name an approver")
    return errors


def grounding_errors(text: str, rules: Iterable[Rule]) -> list[str]:
    """Limits must come from the sentence, and every number in it must be used."""
    used = {
        c.value
        for r in rules
        for c in [*r.when, *r.unless]
        if isinstance(c.value, int) and not isinstance(c.value, bool)
    }
    said = numbers_in(text)
    errors = [f"the number {n} is not in the sentence" for n in sorted(used - said)]
    return errors + [f"the sentence says {n} but no condition uses it" for n in sorted(said - used)]
