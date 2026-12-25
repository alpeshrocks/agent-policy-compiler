"""The whole path from prose to an enforced decision, using recorded model answers."""

import json
import threading
import urllib.request
from collections.abc import Callable
from pathlib import Path

from . import page, run, smt
from .compiler import compile_sentence, replies
from .engine import decide
from .gate import SignOff, load_approved, make_server, sign_off
from .library import build_policy, digest, load_domain, load_sentences, read_rows
from .model import Request
from .ollama import Replay
from .text import describe

POLICY = "refunds"


def main(model: str, folder: Path, port: int, say: Callable[[str], None]) -> None:
    domain = load_domain(POLICY)
    rows = {str(r["id"]): r for r in read_rows(run.raw_path("compile", model, POLICY))}
    say(f"1. Compiling '{domain.title}' from recorded answers of {model} (no model is running)")
    translations = []
    for s in load_sentences(POLICY):
        t, _ = compile_sentence(Replay(replies(rows[f"{POLICY}-{s.number}"])), domain, s)
        translations.append(t)
        rules = "; ".join(describe(r) for r in t.rules) or f"{t.status}: {t.why or t.errors}"
        say(f"   S{s.number}. {s.text}\n       -> {rules}")
    draft = build_policy(domain, translations)

    say("\n2. Checking the rules with Z3")
    for f in smt.check(domain, draft):
        if f.kind != "overlap":
            say(f"   {f.kind}: {f.text}")

    folder.mkdir(parents=True, exist_ok=True)
    (folder / "review.html").write_text(page.render(domain, translations, []))
    say(f"\n3. Review page written to {folder / 'review.html'}")
    decisions = {t.sentence: t.status == "rules" for t in translations}
    review = SignOff(policy=POLICY, digest=digest(draft), reviewer="demo", decisions=decisions)
    approved = sign_off(domain, draft, translations, review)
    path = folder / "approved.json"
    path.write_text(approved.model_dump_json(indent=1))
    say("   For the demo, every sentence that has a rule is approved and the others are rejected.")

    server = make_server(load_approved(path), port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_address[1]}/decide"
    say(f"\n4. Asking the server at {address}")
    base: Request = {"tool": "issue_refund"} | {f.name: f.typical for f in domain.fields}
    try:
        for change in ({"amount": 100}, {"amount": 600}, {"fraud_flag": True}):
            body = json.dumps({**base, **change}).encode()
            with urllib.request.urlopen(address, body, timeout=10) as r:
                answer = json.loads(r.read())
            assert answer["decision"] == decide(domain, approved.policy, {**base, **change}).effect
            say(f"   refund with {change} -> {answer['decision']} ({answer['reason']})")
    finally:
        server.shutdown()
        server.server_close()
