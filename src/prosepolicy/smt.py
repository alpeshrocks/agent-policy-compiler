"""Exact questions about rules, answered by Z3 over every possible request, not a sample."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import z3

from .engine import decide
from .model import Condition, Domain, Effect, FieldSpec, Policy, Request, Rule

RANK = {Effect.ALLOW: 0, Effect.NEEDS_APPROVAL: 1, Effect.DENY: 2}
_COMPARE = {
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
}


class Space:
    """All well-formed requests for one domain. Text values are encoded as small integers."""

    def __init__(self, domain: Domain, prefix: str = "") -> None:
        self.domain = domain
        self.vars: dict[str, Any] = {"tool": z3.Int(prefix + "tool")}
        self.limits: list[Any] = [
            self.vars["tool"] >= 0,
            self.vars["tool"] < len(domain.tools),
        ]
        for f in domain.fields:
            if f.kind == "bool":
                self.vars[f.name] = z3.Bool(prefix + f.name)
                continue
            v = self.vars[f.name] = z3.Int(prefix + f.name)
            low, high = (f.low, f.high) if f.kind == "int" else (0, len(f.values) - 1)
            self.limits += [v >= low, v <= high]

    def swap(self, name: str, var: Any) -> "Space":
        """The same request with one field replaced."""
        other = Space.__new__(Space)
        other.domain = self.domain
        other.vars = {**self.vars, name: var}
        other.limits = self.limits
        return other

    def condition(self, c: Condition) -> Any:
        f = self.domain.field(c.field)
        if f is None:
            raise ValueError(f"unknown field {c.field}")
        v = self.vars[c.field]
        if isinstance(c.value, list):
            inside = z3.Or([v == f.values.index(x) for x in c.value])
            return inside if c.op == "in" else z3.Not(inside)
        return _COMPARE[c.op](v, self._value(f, c.value))

    def _value(self, f: FieldSpec, value: bool | int | str) -> Any:
        if f.kind == "enum":
            return f.values.index(str(value))
        if f.kind == "int" and isinstance(value, str):
            return self.vars[value]
        return value

    def region(self, rule: Rule) -> Any:
        tools = z3.Or([self.vars["tool"] == self.domain.tool_names.index(t) for t in rule.tools])
        when = [self.condition(c) for c in rule.when]
        if rule.unless:
            when.append(z3.Not(z3.And([self.condition(c) for c in rule.unless])))
        return z3.And([tools, *when])

    def regions(self, rules: Iterable[Rule], effect: Effect) -> Any:
        return z3.Or([z3.BoolVal(False), *(self.region(r) for r in rules if r.effect == effect)])

    def outcome(self, policy: Policy) -> Any:
        """Mirror of engine.decide as a number: 0 allow, 1 needs approval, 2 deny."""
        by = {e: self.regions(policy.rules, e) for e in Effect}
        held = {t for h in policy.holds for t in h.tools}
        on_hold = z3.Or(
            [z3.BoolVal(False)]
            + [self.vars["tool"] == self.domain.tool_names.index(t) for t in sorted(held)]
        )
        allowed = z3.If(on_hold, 1, 0)
        rest = z3.If(by[Effect.NEEDS_APPROVAL], 1, z3.If(by[Effect.ALLOW], allowed, 2))
        return z3.If(by[Effect.DENY], 2, rest)

    def find(self, *constraints: Any) -> Request | None:
        """The request nearest to ordinary values that meets the constraints.

        Fixing every field in turn also makes the example the same on every run. Left to
        itself, Z3 may return a different one depending on what it was asked before.
        """
        solver = z3.Solver()
        solver.add(*self.limits, *constraints)
        if solver.check() != z3.sat:
            return None

        def possible(extra: Any) -> bool:
            return bool(solver.check(extra) == z3.sat)

        tool = self.vars["tool"]
        solver.add(tool == next(i for i in range(len(self.domain.tools)) if possible(tool == i)))
        for f in self.domain.fields:
            var, usual = self.vars[f.name], self._value(f, f.typical)
            if f.kind == "bool":
                solver.add(var == (usual if possible(var == usual) else not usual))
            elif f.kind == "enum":
                order = [usual, *range(len(f.values))]
                solver.add(var == next(i for i in order if possible(var == i)))
            else:
                low, high = 0, f.high - f.low
                while low < high:
                    mid = (low + high) // 2
                    if possible(z3.And(var >= usual - mid, var <= usual + mid)):
                        high = mid
                    else:
                        low = mid + 1
                below = possible(var == usual - low)
                solver.add(var == (usual - low if below else usual + low))
        solver.check()
        return self.read(solver.model())

    def read(self, model: Any) -> Request:
        out: Request = {}
        for name, var in self.vars.items():
            v = model.eval(var, model_completion=True)
            f = self.domain.field(name)
            if name == "tool":
                out[name] = self.domain.tool_names[v.as_long()]
            elif f is not None and f.kind == "bool":
                out[name] = bool(z3.is_true(v))
            elif f is not None and f.kind == "enum":
                out[name] = f.values[v.as_long()]
            else:
                out[name] = int(v.as_long())
        return out


def same_meaning(domain: Domain, a: Iterable[Rule], b: Iterable[Rule]) -> bool:
    """True when two rule sets cover exactly the same requests, effect by effect."""
    space, a, b = Space(domain), list(a), list(b)
    differs = z3.Or([space.regions(a, e) != space.regions(b, e) for e in Effect])
    solver = z3.Solver()
    solver.add(*space.limits, differs)
    return bool(solver.check() == z3.unsat)


# How a policy can differ from the reference: (reference outcomes, compiled outcomes).
DRIFT: Mapping[str, tuple[tuple[int, ...], tuple[int, ...]]] = {
    "wrongly_allowed": ((1, 2), (0,)),
    "sent_to_approval_not_denied": ((2,), (1,)),
    "wrongly_denied": ((0, 1), (2,)),
    "sent_to_approval_not_allowed": ((0,), (1,)),
}


def drift(domain: Domain, reference: Policy, other: Policy) -> dict[str, Request]:
    """One example request for every way `other` departs from `reference`."""
    space = Space(domain)
    want, got = space.outcome(reference), space.outcome(other)
    out = {}
    for name, (wants, gots) in DRIFT.items():
        example = space.find(z3.Or([want == w for w in wants]), z3.Or([got == g for g in gots]))
        if example is not None:
            out[name] = example
    return out


@dataclass(frozen=True)
class Finding:
    kind: str
    about: str
    rules: tuple[str, ...]
    text: str
    example: Request | None
    outcome: str | None


def _fields(domain: Domain, rule: Rule) -> set[str]:
    """Every fact a rule tests, including one used as a limit, such as an invoice total."""
    conditions = [*rule.when, *rule.unless]
    named = {c.value for c in conditions if isinstance(c.value, str)}
    return {c.field for c in conditions} | {n for n in named if domain.field(n)}


def find_conflicts(domain: Domain, policy: Policy) -> list[Finding]:
    """Overlaps where the looser rule already mentions everything the stricter one tests.

    A stricter rule that brings a new fact, such as a fraud flag, reads as an ordinary
    exception. One that uses only facts the looser rule also covers contradicts it.
    """
    space, out = Space(domain), []
    for loose in policy.rules:
        for strict in policy.rules:
            if RANK[strict.effect] <= RANK[loose.effect] or loose.sentence == strict.sentence:
                continue
            example = space.find(space.region(loose), space.region(strict))
            if example is None:
                continue
            facts = _fields(domain, strict)
            if not facts or not facts <= _fields(domain, loose):
                text = f"S{strict.sentence} is an exception to S{loose.sentence}."
                out.append(
                    _finding(domain, policy, "overlap", (loose.id, strict.id), text, example)
                )
            else:
                text = (
                    f"S{loose.sentence} says {loose.effect.value} but S{strict.sentence} says "
                    f"{strict.effect.value} for the same request. The stricter one wins."
                )
                out.append(
                    _finding(domain, policy, "conflict", (loose.id, strict.id), text, example)
                )
    return out


def find_unreachable(domain: Domain, policy: Policy) -> list[Finding]:
    """Rules that can never decide anything, because others always decide first."""
    space, out = Space(domain), []
    for i, rule in enumerate(policy.rules):
        mine = space.region(rule)
        example = space.find(mine)
        if example is None:
            text = f"S{rule.sentence} contradicts itself: no request can match it."
            out.append(Finding("unreachable", f"S{rule.sentence}", (rule.id,), text, None, None))
            continue
        stricter = [r for r in policy.rules if RANK[r.effect] > RANK[rule.effect]]
        # An earlier duplicate covers a later one, never both ways round.
        same = [r for j, r in enumerate(policy.rules) if r.effect == rule.effect and j != i]
        if (
            space.find(mine, z3.Not(z3.Or([z3.BoolVal(False), *map(space.region, stricter)])))
            is None
        ):
            text = f"S{rule.sentence} never takes effect: a stricter rule always decides first."
            out.append(_finding(domain, policy, "unreachable", (rule.id,), text, example))
        elif any(
            space.find(mine, z3.Not(space.region(r))) is None
            and (policy.rules.index(r) < i or space.find(space.region(r), z3.Not(mine)) is not None)
            for r in same
        ):
            text = f"S{rule.sentence} adds nothing: another rule with the same result covers it."
            out.append(_finding(domain, policy, "redundant", (rule.id,), text, example))
    return out


def find_gaps(domain: Domain, policy: Policy) -> list[Finding]:
    """Requests no rule mentions. A hole between two covered values is the likeliest mistake."""
    space, out = Space(domain), []

    def covered(s: Space) -> Any:
        return z3.Or([z3.BoolVal(False), *(s.region(r) for r in policy.rules)])

    for i, tool in enumerate(domain.tool_names):
        is_tool = space.vars["tool"] == i
        granting = [r for r in policy.rules if tool in r.tools and r.effect != Effect.DENY]
        if not granting:
            example = space.find(is_tool, z3.Not(covered(space)))
            text = f"No sentence ever permits {tool}, so every call is denied."
            out.append(Finding("gap", tool, (), text, example, Effect.DENY.value))
            continue
        for f in domain.fields:
            if f.kind != "int" or not any(f.name in _fields(domain, r) for r in granting):
                continue
            below, above = z3.Int("below"), z3.Int("above")
            example = space.find(
                is_tool,
                z3.Not(covered(space)),
                below >= f.low,
                below < space.vars[f.name],
                space.vars[f.name] < above,
                above <= f.high,
                covered(space.swap(f.name, below)),
                covered(space.swap(f.name, above)),
            )
            if example:
                text = (
                    f"{tool}: a smaller and a larger {f.name} are both covered, but nothing "
                    f"covers {f.name} = {example[f.name]}. It is denied by default."
                )
                about = f"{tool} {f.name}"
                out.append(Finding("gap", about, (), text, example, Effect.DENY.value))
    return out


def _finding(
    domain: Domain,
    policy: Policy,
    kind: str,
    rules: tuple[str, ...],
    text: str,
    example: Request,
) -> Finding:
    about = " ".join(r.split(".")[0] for r in rules)
    return Finding(kind, about, rules, text, example, decide(domain, policy, example).reason)


def check(domain: Domain, policy: Policy) -> list[Finding]:
    return [
        *find_conflicts(domain, policy),
        *find_unreachable(domain, policy),
        *find_gaps(domain, policy),
    ]


def compare_regions(domain: Domain, a: Iterable[Rule], b: Iterable[Rule], effect: Effect) -> str:
    """How the requests covered by one effect change from `a` to `b`."""
    space = Space(domain)
    first, second = space.regions(a, effect), space.regions(b, effect)
    lost = space.find(first, z3.Not(second)) is not None
    gained = space.find(second, z3.Not(first)) is not None
    return {(False, False): "same", (True, False): "shrinks", (False, True): "grows"}.get(
        (lost, gained), "moves"
    )


def examples(domain: Domain, rule: Rule, most: int = 3) -> list[Request]:
    """A request the rule covers, then near misses that break one condition each."""
    space = Space(domain)
    inside = space.find(space.region(rule))
    out = [inside] if inside else []
    for c in [*rule.when, *rule.unless]:
        kept = [x for x in rule.when if x is not c]
        flipped = z3.Not(space.condition(c)) if c in rule.when else space.condition(c)
        base = space.region(rule.model_copy(update={"when": kept, "unless": []}))
        near = space.find(base, flipped)
        if near and near not in out:
            out.append(near)
    return out[:most]
