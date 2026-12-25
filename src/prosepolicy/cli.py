"""Command line entry point."""

import argparse
import logging
import sys
from pathlib import Path

from . import demo, freeze, report, run, smt
from .gate import SignOff, load_approved, make_server, sign_off
from .library import (
    DEV_POLICY,
    TEST_POLICIES,
    build_policy,
    load_domain,
    reference_policy,
)
from .ollama import Ollama

DEFAULT_MODEL = "qwen2.5-coder:latest"


def _model_run(args: argparse.Namespace) -> int:
    model = Ollama(args.model)
    if args.command == "run":
        for name, (done, left) in run.everything(model, args.minutes).items():
            print(f"{name}: {done} done, {left} left")
        return 0
    names = [args.policy] if args.policy else list(TEST_POLICIES)
    if args.command == "mutate":
        done, left = run.compile_mutations(model, args.minutes)
        print(f"mutations: {done} done, {left} left")
        return 0
    work = run.compile_policy if args.command == "compile" else run.judge_policy
    for name in names:
        done, left = work(model, name, args.minutes / len(names))
        print(f"{args.command} {name}: {done} done, {left} left")
    return 0


def _report(args: argparse.Namespace) -> int:
    summary = report.write(args.model)
    print("\n".join(report.sentence_table(summary)))
    print("\n".join(report.request_table(summary["requests"]["all"])))
    return 0


def _check(args: argparse.Namespace) -> int:
    domain = load_domain(args.policy)
    source = args.source
    policy = (
        reference_policy(args.policy)
        if source == "reference"
        else build_policy(domain, run.load_translations(args.model, args.policy))
    )
    for f in smt.check(domain, policy):
        if f.kind != "overlap" or args.all:
            print(f"{f.kind}: {f.text}\n  example: {f.example}\n  outcome: {f.outcome}")
    return 0


def _approve(args: argparse.Namespace) -> int:
    review = SignOff.model_validate_json(args.review.read_text())
    domain = load_domain(review.policy)
    translations = run.load_translations(args.model, review.policy)
    approved = sign_off(domain, build_policy(domain, translations), translations, review)
    args.out.write_text(approved.model_dump_json(indent=1) + "\n")
    print(f"{len(approved.policy.rules)} rules, {len(approved.policy.holds)} holds -> {args.out}")
    return 0


def _serve(args: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    server = make_server(load_approved(args.approved), args.port)
    print(f"deciding tool calls on http://127.0.0.1:{args.port}/decide")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
    return 0


def _demo(args: argparse.Namespace) -> int:
    demo.main(args.model, Path(".demo"), args.port, print)
    return 0


def _frozen(args: argparse.Namespace) -> int:
    changed = freeze.changed() + freeze.changed_translators()
    print("changed since the freeze: " + ", ".join(changed) if changed else "unchanged")
    return 1 if changed else 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="policyc", description="Compile written policies into rules.")
    sub = p.add_subparsers(dest="command", required=True)
    for name, text in (
        ("compile", "translate a policy with a local model"),
        ("judge", "baseline: the model decides each request from the prose"),
        ("mutate", "translate the edited sentences"),
        ("run", "all three in turn, as far as the time allows"),
    ):
        s = sub.add_parser(name, help=text)
        s.add_argument("--policy", choices=[*TEST_POLICIES, DEV_POLICY])
        s.add_argument("--model", default=DEFAULT_MODEL)
        s.add_argument("--minutes", type=float, default=6)
        s.set_defaults(run=_model_run)

    s = sub.add_parser("report", help="score the stored answers and rewrite the results")
    s.set_defaults(run=_report)
    s = sub.add_parser("check", help="conflicts, unreachable rules and gaps")
    s.add_argument("policy", choices=[*TEST_POLICIES, DEV_POLICY])
    s.add_argument("--source", choices=["compiled", "reference"], default="compiled")
    s.add_argument("--all", action="store_true", help="also list ordinary exceptions")
    s.set_defaults(run=_check)
    s = sub.add_parser("approve", help="turn a saved review into an enforceable policy")
    s.add_argument("review", type=Path)
    s.add_argument("--out", type=Path, default=Path("approved.json"))
    s.set_defaults(run=_approve)
    s = sub.add_parser("serve", help="decide tool calls with an approved policy")
    s.add_argument("approved", type=Path)
    s.add_argument("--port", type=int, default=8730)
    s.set_defaults(run=_serve)
    s = sub.add_parser("demo", help="the whole path, offline, from recorded answers")
    s.add_argument("--port", type=int, default=8731)
    s.set_defaults(run=_demo)
    s = sub.add_parser("frozen", help="confirm test material and translators are unchanged")
    s.set_defaults(run=_frozen)
    for s in sub.choices.values():
        if s.get_default("model") is None:
            s.add_argument("--model", default=DEFAULT_MODEL)
    return p


def main() -> None:
    args = build_parser().parse_args()
    sys.exit(args.run(args))
