"""The deterministic evaluator. It has no model in it and denies unless a rule says otherwise."""

import operator
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from .model import STRICTNESS, Condition, Domain, Effect, Policy, Request, Rule, Scalar

COMPARE: dict[str, Callable[[int, int], bool]] = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}


@dataclass(frozen=True)
class Decision:
    effect: Effect
    rules: tuple[str, ...]
    reason: str


def request_errors(domain: Domain, request: Mapping[str, object]) -> list[str]:
    """Every field must be present and well typed, so conditions never meet an unknown."""
    errors = []
    if request.get("tool") not in domain.tool_names:
        errors.append(f"unknown tool {request.get('tool')!r}")
    for f in domain.fields:
        v = request.get(f.name)
        if f.kind == "bool":
            ok = isinstance(v, bool)
        elif f.kind == "enum":
            ok = isinstance(v, str) and v in f.values
        else:
            ok = isinstance(v, int) and not isinstance(v, bool) and f.low <= v <= f.high
        if not ok:
            errors.append(f"{f.name} is missing or not a valid {f.kind}")
    known = {f.name for f in domain.fields} | {"tool"}
    errors += [f"unknown field {k}" for k in request if k not in known]
    return errors


def holds(c: Condition, request: Request) -> bool:
    actual = request[c.field]
    if c.op == "in":
        return actual in c.value if isinstance(c.value, list) else False
    if c.op == "not_in":
        return actual not in c.value if isinstance(c.value, list) else False
    expected: object = c.value
    if isinstance(actual, int) and not isinstance(actual, bool) and isinstance(expected, str):
        expected = request[expected]
    if c.op == "==":
        return actual == expected
    if c.op == "!=":
        return actual != expected
    if not isinstance(actual, int) or not isinstance(expected, int):
        return False
    return COMPARE[c.op](actual, expected)


def matches(rule: Rule, request: Request) -> bool:
    if request["tool"] not in rule.tools or not all(holds(c, request) for c in rule.when):
        return False
    return not (rule.unless and all(holds(c, request) for c in rule.unless))


def decide(domain: Domain, policy: Policy, request: Mapping[str, Scalar]) -> Decision:
    """Strictest matching rule wins; no match, or a malformed request, is a denial."""
    if errors := request_errors(domain, request):
        return Decision(Effect.DENY, (), "invalid request: " + "; ".join(errors))
    req = dict(request)
    hit = [r for r in policy.rules if matches(r, req)]
    if not hit:
        return Decision(Effect.DENY, (), "no rule allows this")
    effect = max((r.effect for r in hit), key=STRICTNESS.__getitem__)
    deciding = tuple(r.id for r in hit if r.effect == effect)
    if effect == Effect.ALLOW:
        held = [h for h in policy.holds if req["tool"] in h.tools]
        if held:
            names = ", ".join(f"S{h.sentence}" for h in held)
            return Decision(
                Effect.NEEDS_APPROVAL, deciding, f"on hold: {names} still needs a person"
            )
    return Decision(effect, deciding, f"{effect.value} by {', '.join(deciding)}")
