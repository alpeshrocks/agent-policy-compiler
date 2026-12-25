"""The one-line text form of a rule. The model writes it, people read it, and JSON stores it.

needs_approval issue_refund when amount > 500 unless role == finance_manager by finance_manager
"""

import re

from .model import OPS, Condition, Domain, Effect, Op, Rule

_LINE = re.compile(
    r"^(?P<effect>allow|deny|needs_approval) (?P<tools>.+?)"
    r"(?: when (?P<when>.+?))?(?: unless (?P<unless>.+?))?(?: by (?P<approver>\w+))?$"
)
_CONDITION = re.compile(r"^(\w+) (==|!=|<=|>=|<|>|in|not_in) (.+)$")


def _condition(domain: Domain, text: str) -> Condition:
    m = _CONDITION.match(text.strip())
    if m is None:
        raise ValueError(f"cannot read the condition {text!r}; write: field op value")
    field, raw = domain.field(m[1]), m[3].strip().strip("[]")
    op: Op = next(o for o in OPS if o == m[2])
    if op in ("in", "not_in"):
        return Condition(field=m[1], op=op, value=[v.strip(" '\"") for v in raw.split(",")])
    value: bool | int | str = raw.strip("'\"")
    if field is not None and field.kind == "bool" and raw in ("true", "false"):
        value = raw == "true"
    elif re.fullmatch(r"\$?\d[\d,]*%?", raw):
        value = int(re.sub(r"\D", "", raw))
    return Condition(field=m[1], op=op, value=value)


def _conditions(domain: Domain, text: str | None) -> list[Condition]:
    return [_condition(domain, part) for part in text.split(" and ")] if text else []


def parse_rule(domain: Domain, line: str) -> Rule:
    """Raises ValueError with advice the model can act on."""
    m = _LINE.match(" ".join(line.split()).rstrip("."))
    if m is None:
        raise ValueError(f"cannot read the rule {line!r}; start with allow, deny or needs_approval")
    return Rule(
        effect=Effect(m["effect"]),
        tools=[t.strip() for t in m["tools"].split(",")],
        when=_conditions(domain, m["when"]),
        unless=_conditions(domain, m["unless"]),
        approver=m["approver"],
    )


def _words(conditions: list[Condition]) -> str:
    out = []
    for c in conditions:
        value = ", ".join(c.value) if isinstance(c.value, list) else str(c.value)
        out.append(f"{c.field} {c.op} {value.lower() if isinstance(c.value, bool) else value}")
    return " and ".join(out)


def describe(rule: Rule) -> str:
    out = f"{rule.effect.value} {', '.join(rule.tools)}"
    if rule.when:
        out += f" when {_words(rule.when)}"
    if rule.unless:
        out += f" unless {_words(rule.unless)}"
    return out + (f" by {rule.approver}" if rule.approver else "")
