"""Test requests built from the reference rules, with values on both sides of every limit."""

import json
import random
from typing import Any

from .engine import decide
from .library import POLICIES, load_domain, reference_policy
from .model import Condition, Domain, Effect, FieldSpec, Request, Rule

PER_RULE = 14
RANDOM = 80
JUDGE_PER_EFFECT = 13


def _any_value(f: FieldSpec, rng: random.Random) -> bool | int | str:
    if f.kind == "bool":
        return rng.random() < 0.5
    if f.kind == "enum":
        return rng.choice(f.values)
    return rng.randint(f.low, f.high)


def _choose(domain: Domain, c: Condition, req: Request, want: bool, rng: random.Random) -> None:
    """Set one field so the condition is true, or just barely false."""
    f = domain.field(c.field)
    assert f is not None
    if f.kind == "bool":
        req[f.name] = (c.value == (c.op == "==")) == want
    elif f.kind == "enum":
        listed = c.value if isinstance(c.value, list) else [c.value]
        positive = c.op in ("==", "in")
        options = [v for v in f.values if (v in listed) == (positive == want)]
        req[f.name] = rng.choice(options)
    else:
        limit = req[c.value] if isinstance(c.value, str) else c.value
        if isinstance(c.value, str):
            limit = req[c.value] = rng.randint(f.low + 2, f.high // 4)
        assert isinstance(limit, int)
        near = [limit - 1, limit, limit + 1]
        far = [rng.randint(f.low, max(f.low, limit)), rng.randint(min(limit, f.high), f.high)]
        test = {"<": -1, "<=": -1, ">": 1, ">=": 1}[c.op]
        inclusive = c.op in ("<=", ">=")

        def ok(v: int) -> bool:
            truth = (v - limit) * test > 0 or (inclusive and v == limit)
            return truth == want and f.low <= v <= f.high

        pool = [v for v in near if ok(v)] * 2 + [v for v in far if ok(v)]
        req[f.name] = rng.choice(pool)


def _request(domain: Domain, rule: Rule, flip: Condition | None, rng: random.Random) -> Request:
    req: Request = {"tool": rng.choice(rule.tools)}
    for f in domain.fields:
        req[f.name] = f.typical if rng.random() < 0.85 else _any_value(f, rng)
    for c in rule.when:
        _choose(domain, c, req, c is not flip, rng)
    for c in rule.unless:
        _choose(domain, c, req, rng.random() < 0.4, rng)
    return req


def generate(name: str, seed: int = 7) -> list[dict[str, Any]]:
    """Requests with the reference decision. Never looks at compiled rules."""
    domain, policy = load_domain(name), reference_policy(name)
    rng = random.Random(f"{name}-{seed}")  # noqa: S311
    rows: dict[str, dict[str, Any]] = {}

    def add(req: Request, origin: str) -> None:
        key = json.dumps(req, sort_keys=True)
        decision = decide(domain, policy, req).effect.value
        rows.setdefault(key, {"request": req, "origin": origin, "expected": decision})

    for rule in policy.rules:
        for i in range(PER_RULE):
            flip = rng.choice(rule.when) if rule.when and i % 2 else None
            add(_request(domain, rule, flip, rng), f"S{rule.sentence}")
    for _ in range(RANDOM):
        req: Request = {"tool": rng.choice(domain.tool_names)}
        req |= {f.name: _any_value(f, rng) for f in domain.fields}
        add(req, "random")
    out = list(rows.values())
    rng.shuffle(out)
    left = dict.fromkeys((e.value for e in Effect), JUDGE_PER_EFFECT)
    for i, row in enumerate(out):
        row["id"] = f"{name}-{i}"
        row["judge"] = row["origin"] != "random" and left[row["expected"]] > 0
        left[row["expected"]] -= bool(row["judge"])
    return out


def write(name: str) -> int:
    rows = generate(name)
    path = POLICIES / name / "requests.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return len(rows)
