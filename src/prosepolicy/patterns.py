"""Baseline: a pattern-based parser with no model. It uses the word lists in domain.json."""

import re

from .library import mentioned_tools
from .model import Condition, Domain, Effect, FieldSpec, Op, Rule, Sentence, Translation
from .validate import NUMBER_WORDS

NUMBER = r"\$?(\d[\d,]*|" + "|".join(NUMBER_WORDS) + r")"
LIMITS: list[tuple[str, Op]] = [
    (rf"{NUMBER}(?: \w+)? or (?:less|fewer)", "<="),
    (rf"{NUMBER}(?: \w+)? or more", ">="),
    (rf"(?:up to|at most) {NUMBER}", "<="),
    (rf"(?:at least) {NUMBER}", ">="),
    (rf"(?:more than|over|above|longer than) {NUMBER}", ">"),
    (rf"(?:less than|under|within the last) {NUMBER}", "<"),
]
FORBID = r"\b(must not|may not|not allowed|can never|must never|never|nobody|no|do not|refused)\b"
DEMAND = r"\b(must have|requires?)\b"
APPROVE = r"\b(needs?|must be|require) (?:an? )?approv(?:al|ed)\b"
PERMIT = r"\bmay\b|\bcan\b|\ballowed\b"
FLIP: dict[Op, Op] = {"<": ">=", "<=": ">", ">": "<=", ">=": "<", "==": "!=", "!=": "=="}


def _number(text: str) -> int:
    return NUMBER_WORDS[text] if text in NUMBER_WORDS else int(text.replace(",", ""))


def _limits(domain: Domain, text: str) -> list[Condition]:
    out: list[Condition] = []
    ints = [f for f in domain.fields if f.kind == "int"]
    for pattern, op in LIMITS:
        for m in re.finditer(pattern, text):
            tail = text[m.end(1) : m.end(1) + 30]
            words = {f.name: f.words if isinstance(f.words, list) else [] for f in ints}
            near = [
                f for f in ints if any(re.match(rf"\W*(\w+ )?{w}\b", tail) for w in words[f.name])
            ]
            name = near[0].name if near else ints[0].name
            c = Condition(field=name, op=op, value=_number(m[1]))
            if c not in out:
                out.append(c)
    if big := re.search(r"larger than the (.+?)(?:\.|$)", text):
        for f in ints[1:]:
            if isinstance(f.words, list) and any(w in big[1] for w in f.words):
                out.append(Condition(field=ints[0].name, op=">", value=f.name))
    return out


def _facts(domain: Domain, text: str) -> list[Condition]:
    out: list[Condition] = []
    for f in domain.fields:
        if f.kind == "enum" and isinstance(f.words, dict):
            hit = [v for v, ws in f.words.items() if any(re.search(rf"\b{w}", text) for w in ws)]
            if hit:
                one = len(hit) == 1
                value: str | list[str] = hit[0] if one else hit
                out.append(Condition(field=f.name, op="==" if one else "in", value=value))
        elif f.kind == "bool" and (c := _flag(f, text)):
            out.append(c)
    return out


def _flag(f: FieldSpec, text: str) -> Condition | None:
    for w in f.words:
        if re.search(rf"\b{w}", text):
            absent = re.search(rf"(without|not|no) (a |an |been )?(\w+ )?{w}", text)
            return Condition(field=f.name, op="==", value=not absent)
    return None


def _effect(text: str) -> Effect | None:
    if re.search(APPROVE, text):
        return Effect.NEEDS_APPROVAL
    if re.search(FORBID, text) or re.search(DEMAND, text):
        return Effect.DENY
    return Effect.ALLOW if re.search(PERMIT, text) else None


def translate(domain: Domain, sentence: Sentence) -> Translation:
    text = sentence.text.lower()
    main, _, exception = text.partition("unless")
    effect = _effect(main)
    conditions = [*_facts(domain, main), *_limits(domain, main)]
    if effect == Effect.DENY and re.search(DEMAND, main):
        conditions = _negate_last(conditions)
    unless = [*_facts(domain, exception), *_limits(domain, exception)] if exception else []
    if effect is None or not conditions:
        why = "background" if effect is None else "vague"
        return Translation(
            sentence=sentence.number, text=sentence.text, status="cannot_enforce", why=why
        )
    approver = None
    if effect == Effect.NEEDS_APPROVAL:
        tail = main.split("approv", 1)[1]
        named = [a for a in domain.approvers if a.replace("_", " ") in tail]
        approver = named[0] if named else domain.approvers[0]
        # The approver is not the person making the call.
        conditions = [c for c in conditions if c.field != "role"]
    rule = Rule(
        effect=effect,
        tools=mentioned_tools(domain, main),
        when=conditions,
        unless=unless,
        approver=approver,
    )
    return Translation(sentence=sentence.number, text=sentence.text, status="rules", rules=[rule])


def _negate_last(conditions: list[Condition]) -> list[Condition]:
    """'Must have X' forbids calls without X."""
    if not conditions:
        return []
    *rest, last = conditions
    if isinstance(last.value, bool):
        return [*rest, last.model_copy(update={"value": not last.value})]
    return [*rest, last.model_copy(update={"op": FLIP.get(last.op, last.op)})]
