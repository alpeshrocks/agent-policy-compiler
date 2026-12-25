"""The enforcing side: human sign-off, then a small local server that decides each tool call."""

import json
import logging
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from .engine import decide
from .library import digest, load_domain, mentioned_tools
from .model import Domain, Hold, Policy, Translation

log = logging.getLogger(__name__)
MAX_BODY = 64_000


class SignOff(BaseModel):
    """What the review page saves: one decision per sentence, tied to the exact rules shown."""

    model_config = ConfigDict(extra="forbid")

    policy: str
    digest: str
    reviewer: str
    decisions: dict[int, bool]


class Approved(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy: Policy
    digest: str
    reviewer: str
    approved_at: str


def sign_off(
    domain: Domain, draft: Policy, translations: list[Translation], review: SignOff
) -> Approved:
    """Turn a reviewed draft into an enforceable policy. A rejected sentence becomes a hold."""
    if review.policy != draft.domain or review.digest != digest(draft):
        raise ValueError("this review is for a different version of the rules")
    if not review.reviewer.strip():
        raise ValueError("a named reviewer is required")
    missing = [t.sentence for t in translations if t.sentence not in review.decisions]
    if missing:
        raise ValueError(f"no decision for sentences {missing}")
    rejected = {n for n, ok in review.decisions.items() if not ok}
    holds = [h for h in draft.holds if h.sentence not in rejected]
    for t in translations:
        if t.sentence in rejected:
            tools = sorted(
                {*mentioned_tools(domain, t.text), *(x for r in t.rules for x in r.tools)}
            )
            holds.append(Hold(sentence=t.sentence, tools=tools, reason="rejected by the reviewer"))
    # A rejected restriction stays in force, because dropping it could only loosen the policy.
    rules = [r for r in draft.rules if r.sentence not in rejected or r.effect != "allow"]
    final = Policy(domain=draft.domain, rules=rules, holds=holds)
    return Approved(
        policy=final,
        digest=digest(final),
        reviewer=review.reviewer,
        approved_at=time.strftime("%Y-%m-%d %H:%M:%S"),
    )


def load_approved(path: Path) -> Approved:
    """Refuses drafts and files edited after sign-off."""
    approved = Approved.model_validate_json(path.read_text())
    if digest(approved.policy) != approved.digest:
        raise ValueError("the rules were changed after they were approved")
    return approved


def make_server(approved: Approved, port: int) -> ThreadingHTTPServer:
    domain = load_domain(approved.policy.domain)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: dict[str, Any]) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            if self.path != "/decide" or size > MAX_BODY:
                self._send(404, {"error": "POST a request to /decide"})
                return
            try:
                request = json.loads(self.rfile.read(size))
            except ValueError:
                request = None
            if not isinstance(request, dict):
                self._send(400, {"decision": "deny", "reason": "the request is not a JSON object"})
                return
            found = decide(domain, approved.policy, request)
            log.info("%s %s: %s", request.get("tool"), found.effect.value, found.reason)
            approvers = {r.approver for r in approved.policy.rules if r.id in found.rules}
            self._send(
                200,
                {
                    "decision": found.effect.value,
                    "rules": list(found.rules),
                    "reason": found.reason,
                    "approver": sorted(a for a in approvers if a),
                },
            )

        def log_message(self, format: str, *args: Any) -> None:
            log.debug(format, *args)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
