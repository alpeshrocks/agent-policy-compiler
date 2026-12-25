"""Turns one sentence into typed rules with a language model, and refuses any that fail checks."""

from collections.abc import Mapping
from typing import Any

from .model import Domain, Sentence, Translation
from .ollama import Message, Model, parse
from .text import parse_rule
from .validate import grounding_errors, rule_errors

MAX_REPAIRS = 2
REASONS = ("vague", "missing_data", "background")

SYSTEM = """You translate one sentence of a company policy into rules that a server enforces on \
tool calls. Answer in compact JSON with three keys: reading, cannot_enforce, rules.

Each rule is one line of text:
EFFECT TOOL when CONDITION and CONDITION unless CONDITION by APPROVER
The parts "when", "unless" and "by" are optional. A condition is: field op value, where op is ==, \
!=, <, <=, >, >= or in. After "in" write values with commas. A value may be a number, true, false, \
a listed word, or the name of another number field. Several tools are separated by commas.

Choose EFFECT in this order:
1. needs_approval: the sentence says a person must approve or that approval is needed. End the \
rule with "by" and the approver.
2. deny: the sentence forbids something. Also when it demands something: write a deny rule for the \
calls that do NOT meet the demand.
3. allow: the sentence gives permission.
Calls that no rule mentions are already denied, so do not add rules for them.

If the sentence says "unless", keep that word in the rule and put the exception after it as \
stated. Do not turn it into an opposite condition.

Numbers: "up to X" and "X or less" are <=. "less than X" and "under X" are <. "more than X", "over \
X", "above X" and "larger than X" are >. "at least X" and "X or more" are >=. Copy \
numbers exactly.

Keep every condition the sentence states: who, what, how much, when, why. Check each part of the \
sentence against the field list. If one part has no field, such as a feeling, a reason or an \
event, the whole sentence is missing_data.

cannot_enforce is "no" when you can write rules. Otherwise rules is empty and cannot_enforce is:
- "vague": the sentence asks for judgement or good behaviour, with nothing to test.
- "missing_data": the sentence depends on a fact that no field holds. Never drop that fact and \
never use a different field instead.
- "background": the sentence explains the policy and orders nothing.

reading is the sentence in your own words, at most 12 words.

Examples, for a library with tools lend_book, waive_fee and fields fee, days, role (member, \
librarian, volunteer), reference_only (true/false), has_card (true/false), approver head_librarian:

Sentence: Librarians and volunteers may waive late fees of $5 or less.
{"reading":"librarians and volunteers can waive fees up to 5","cannot_enforce":"no","rules":\
["allow waive_fee when role in librarian, volunteer and fee <= 5"]}

Sentence: A borrower must have a library card, unless the loan is shorter than 2 days.
{"reading":"no lending without a card, except loans under 2 days","cannot_enforce":"no","rules":\
["deny lend_book when has_card == false unless days < 2"]}

Sentence: Loans of 30 days or more must be approved by the head librarian.
{"reading":"head librarian approves loans of 30 days or longer","cannot_enforce":"no","rules":\
["needs_approval lend_book when days >= 30 by head_librarian"]}

Sentence: Members may borrow for longer if they are ill.
{"reading":"ill members can borrow longer; no field says who is ill","cannot_enforce":\
"missing_data","rules":[]}
"""


def describe_domain(domain: Domain) -> str:
    lines = [f"Policy area: {domain.title}", "Tools:"]
    lines += [f"- {t.name}: {t.description}" for t in domain.tools]
    lines.append("Fields:")
    for f in domain.fields:
        kind = {"int": "number", "bool": "true/false", "enum": "one of " + ", ".join(f.values)}
        lines.append(f"- {f.name} ({kind[f.kind]}): {f.description}")
    lines.append("Approvers: " + ", ".join(domain.approvers))
    return "\n".join(lines)


SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "reading": {"type": "string"},
        "cannot_enforce": {"enum": ["no", *REASONS]},
        "rules": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
    },
    "required": ["reading", "cannot_enforce", "rules"],
}


def read_reply(domain: Domain, text: str, reply: str) -> tuple[Translation | None, list[str]]:
    """Either a translation that passes every check, or the reasons it does not."""
    body = parse(reply)
    if not isinstance(body, dict):
        return None, ["the answer was not complete JSON"]
    why, lines = body.get("cannot_enforce"), body.get("rules")
    reading = str(body.get("reading", ""))
    if not isinstance(lines, list) or why not in ("no", *REASONS):
        return None, ["the answer needs the keys reading, cannot_enforce and rules"]
    if why != "no":
        if lines:
            return None, ["when cannot_enforce is not 'no', rules must be empty"]
        done = Translation(sentence=0, text=text, status="cannot_enforce", why=why, reading=reading)
        return done, []
    if not lines:
        return None, ["write at least one rule, or say why it cannot be enforced"]
    rules, errors = [], []
    for line in lines:
        try:
            rule = parse_rule(domain, str(line))
        except ValueError as e:
            errors.append(str(e))
            continue
        errors += rule_errors(domain, rule)
        rules.append(rule)
    errors += grounding_errors(text, rules)
    if errors:
        return None, list(dict.fromkeys(errors))
    return Translation(sentence=0, text=text, status="rules", reading=reading, rules=rules), []


def compile_sentence(
    model: Model, domain: Domain, sentence: Sentence
) -> tuple[Translation, list[dict[str, Any]]]:
    """Ask, check, and give the model at most two chances to fix what the checks found."""
    messages: list[Message] = [
        {"role": "system", "content": SYSTEM + "\n" + describe_domain(domain)},
        {"role": "user", "content": f"Sentence: {sentence.text}"},
    ]
    log: list[dict[str, Any]] = []
    errors: list[str] = []
    for attempt in range(1, MAX_REPAIRS + 2):
        reply = model.chat(messages, SCHEMA, 200)
        found, errors = read_reply(domain, sentence.text, reply.text)
        log.append(
            {
                "reply": reply.text,
                "errors": errors,
                "prompt_tokens": reply.prompt_tokens,
                "output_tokens": reply.output_tokens,
                "seconds": reply.seconds,
            }
        )
        if found:
            return found.model_copy(update={"sentence": sentence.number, "attempts": attempt}), log
        messages += [
            {"role": "assistant", "content": reply.text},
            {"role": "user", "content": "Fix this and answer again: " + "; ".join(errors)},
        ]
    failed = Translation(
        sentence=sentence.number,
        text=sentence.text,
        status="failed",
        errors=errors,
        attempts=MAX_REPAIRS + 1,
    )
    return failed, log


def replies(row: Mapping[str, Any]) -> list[str]:
    """The recorded model replies of one stored row, for replaying a compile without a model."""
    return [str(a["reply"]) for a in row["log"]]
