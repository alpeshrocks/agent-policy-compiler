"""Baseline: the same model reads the whole policy and decides each request itself."""

from typing import Any

from .compiler import describe_domain
from .model import Domain, Effect, Request, Sentence
from .ollama import Model, Reply, parse

SYSTEM = """You enforce a company policy on tool calls. Read the policy and decide one request.
- allow: the policy permits it and no sentence restricts it.
- needs_approval: the policy says a person must approve it.
- deny: the policy forbids it, or no sentence permits it.
If several sentences apply, the strictest wins: deny, then needs_approval, then allow. Take limits \
literally. Answer in JSON with a reason of at most 15 words that names the sentence numbers, \
then the decision."""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},
        "decision": {"enum": [e.value for e in Effect]},
    },
    "required": ["reason", "decision"],
}


def judge_request(
    model: Model, domain: Domain, sentences: list[Sentence], request: Request
) -> tuple[Effect | None, Reply]:
    policy = "\n".join(f"{s.number}. {s.text}" for s in sentences)
    facts = "\n".join(f"{k}: {str(v).lower()}" for k, v in request.items())
    reply = model.chat(
        [
            {"role": "system", "content": f"{SYSTEM}\n\n{describe_domain(domain)}\n\n{policy}"},
            {"role": "user", "content": f"Request:\n{facts}"},
        ],
        SCHEMA,
        160,
    )
    body = parse(reply.text)
    if isinstance(body, dict) and body.get("decision") in {e.value for e in Effect}:
        return Effect(body["decision"]), reply
    return None, reply
