"""Scores the stored model answers and writes every number the README shows. Runs no model."""

import json
from collections import Counter
from typing import Any

from . import page, patterns, run, score
from .freeze import FROZEN, changed
from .library import (
    DEV_POLICY,
    RESULTS,
    ROOT,
    TEST_POLICIES,
    load_domain,
    load_reference,
    load_sentences,
    read_rows,
)
from .model import Translation

BEGIN, END = "<!-- results:begin -->", "<!-- results:end -->"
METHOD_NOTES = {
    "compiled": "Compiled rules",
    "compiled, unenforceable sentences on hold": "Compiled rules, unenforceable sentences on hold",
    "compiled, first answers only": "Compiled rules, no repair (added after seeing the results)",
    "pattern parser": "Pattern parser, no model",
    "compiled and parser must agree": "Compiled rules and parser must agree",
    "deny everything": "Deny everything",
    "model judges each request": "Model judges each request from the prose",
}


def _pct(pair: tuple[float, float]) -> str:
    return f"{100 * pair[0]:.0f}% to {100 * pair[1]:.0f}%"


def _tokens(rows: list[dict[str, Any]]) -> dict[str, Any]:
    calls = [a for r in rows for a in r.get("log", [r])]
    loads = [float(r["load"]) for r in rows]
    return {
        "model_calls": len(calls),
        "output_tokens": sum(int(c["output_tokens"]) for c in calls),
        "seconds": round(sum(float(c["seconds"]) for c in calls), 1),
        "load_average": [min(loads), max(loads)] if loads else [],
        "first": min((str(r["at"]) for r in rows), default=None),
        "prompts": sorted({str(r["prompt"]) for r in rows}),
    }


def development() -> list[dict[str, Any]]:
    """The tuning history: every prompt tried, scored on the development policy only."""
    domain = load_domain(DEV_POLICY)
    entries = {e.sentence: e for e in load_reference(DEV_POLICY)}
    parsed = [patterns.translate(domain, s) for s in load_sentences(DEV_POLICY)]
    tries = {"pattern parser": parsed}
    for path in sorted((RESULTS / "dev").glob("compile-*.jsonl")):
        rows = read_rows(path)
        tries[path.stem] = [Translation.model_validate(r["translation"]) for r in rows]
    out = []
    for name, ts in tries.items():
        wrong = [t.sentence for t in ts if not score.is_right(domain, entries[t.sentence], t)]
        out.append({"try": name, "sentences": len(ts), "wrong": wrong})
    return out


def complete(model: str) -> bool:
    want = sum(len(load_sentences(p)) for p in TEST_POLICIES)
    return sum(len(run.load_translations(model, p)) for p in TEST_POLICIES) == want


def build(model: str) -> dict[str, Any]:
    if not complete(model):
        raise RuntimeError("some sentences have not been compiled yet: run `make compile`")
    translations = {p: run.load_translations(model, p) for p in TEST_POLICIES}
    sentences: list[dict[str, Any]] = []
    checks = {}
    for policy, ts in translations.items():
        scored = score.score_sentences(policy, ts)
        score.score_agreement(policy, scored, ts)
        sentences += scored
        checks[policy] = score.score_checks(policy, ts)
    after = {
        str(r["id"]): Translation.model_validate(r["translation"])
        for r in read_rows(run.raw_path("mutations", model, "all"))
    }
    mutations = []
    if len(after) == len(run.load_mutations()):
        mutations = score.score_mutations(
            lambda p, n: next(t for t in translations[p] if t.sentence == n),
            lambda m: after[m["id"]],
        )
    raw = {
        kind: [r for p in names for r in read_rows(run.raw_path(kind, model, p))]
        for kind, names in (
            ("compile", TEST_POLICIES),
            ("mutations", ("all",)),
            ("judge", TEST_POLICIES),
        )
    }
    return {
        "model": model,
        "frozen_at": json.loads(FROZEN.read_text())["frozen_at"],
        "test_material_changed_since": changed(),
        "development": development(),
        "sentences": sentences,
        "blame": score.blame(translations, sentences),
        "requests": score.score_requests(model, TEST_POLICIES),
        "mutations": mutations,
        "checks": checks,
        "cost": {k: _tokens(v) for k, v in raw.items()},
    }


def request_table(rows: dict[str, Any]) -> list[str]:
    out = [
        "| Method | Right | Wrongly allowed | 95% interval | Wrongly denied | 95% interval "
        "| Correctly allowed with no person | Wrongly sent to a person |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, r in rows.items():
        out.append(
            f"| {METHOD_NOTES[name]} | {r['right']} of {r['requests']} "
            f"| {r['wrongly_allowed']} of {r['should_not_be_allowed']} "
            f"| {_pct(r['wrongly_allowed_95'])} "
            f"| {r['wrongly_denied']} of {r['should_not_be_denied']} "
            f"| {_pct(r['wrongly_denied_95'])} "
            f"| {r['allowed_correctly']} of {r['should_be_allowed']} "
            f"| {r['approval_not_allowed'] + r['approval_not_denied']} |"
        )
    return out


def sentence_table(summary: dict[str, Any]) -> list[str]:
    out = [
        "| Policy | Sentences | Right | 95% interval | Too loose | Too strict | Other wrong |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    groups = [(load_domain(p).title, [p]) for p in TEST_POLICIES] + [("All", list(TEST_POLICIES))]
    for title, names in groups:
        rows = [r for r in summary["sentences"] if r["policy"] in names]
        kinds = Counter(r["kind"] for r in rows)
        right, n = kinds["right"], len(rows)
        other = n - right - kinds["too loose"] - kinds["too strict"]
        out.append(
            f"| {title} | {n} | {right} | {_pct(score.wilson(right, n))} "
            f"| {kinds['too loose']} | {kinds['too strict']} | {other} |"
        )
    return out


def mutation_table(rows: list[dict[str, Any]]) -> list[str]:
    names = {
        "number": "Limit changed",
        "modality": '"must not" and "may" swapped, or approval dropped',
        "exception": '"unless" or condition removed',
    }
    out = [
        "| Edit | Edits | Rule moved the right way | New rule exactly right | No change in rule |",
        "| --- | --- | --- | --- | --- |",
    ]
    groups = [(title, [r for r in rows if r["kind"] == kind]) for kind, title in names.items()]
    groups += [
        ("All", rows),
        ("Of these, original sentence compiled right", [r for r in rows if r["original_right"]]),
        ("Of these, original compiled wrong", [r for r in rows if not r["original_right"]]),
    ]
    for title, some in groups:
        cells = [sum(r[k] for r in some) for k in ("right_way", "right", "ignored")]
        out.append(f"| {title} | {len(some)} | {' | '.join(map(str, cells))} |")
    return out


def readme_block(summary: dict[str, Any]) -> str:
    lines = [*sentence_table(summary), "", *request_table(summary["requests"]["all"])]
    return "\n".join(lines)


def agreement(summary: dict[str, Any]) -> dict[str, int]:
    """Does disagreement with the pattern parser point at the wrong sentences?"""
    rows = summary["sentences"]
    flagged = [r for r in rows if not r["parser_agrees"]]
    return {
        "sentences": len(rows),
        "parser_right": sum(r["parser_right"] for r in rows),
        "flagged": len(flagged),
        "wrong": sum(not r["right"] for r in rows),
        "wrong_and_flagged": sum(not r["right"] for r in flagged),
        "both_wrong": sum(not r["right"] and not r["parser_right"] for r in rows),
        "same_mistake": sum(not r["right"] and r["parser_agrees"] for r in rows),
    }


def repair_lines(summary: dict[str, Any]) -> list[str]:
    out = ["", "## Sentences that needed repair", ""]
    for r in summary["sentences"]:
        if r["attempts"] > 1:
            end = "not understood, on hold" if r["status"] == "failed" else "accepted"
            verdict = "right" if r["right"] else f"wrong ({r['kind']})"
            out.append(f"- {r['policy']} S{r['sentence']}: {end}, {verdict}.")
    return out


def results_page(summary: dict[str, Any]) -> str:
    a = agreement(summary)
    cost, judged = summary["cost"], summary["requests"]["judged"]
    out = [
        "# Results",
        "",
        "Written by `policyc report` from the raw rows in `results/raw/`. Do not edit by hand.",
        "",
        f"Model: `{summary['model']}`, temperature 0, one run per sentence. Test material frozen "
        f"at {summary['frozen_at']}, first test compile at {cost['compile']['first']}.",
        "",
        "## Sentences",
        "",
        "Right means the solver found no request that the compiled and reference rules treat "
        "differently. Too loose means some request is allowed that should not be, when only this "
        "sentence is swapped into the reference policy.",
        "",
        *sentence_table(summary),
        "",
        "## A second translator as a warning light",
        "",
        f"The pattern parser gets {a['parser_right']} of {a['sentences']} sentences right on its "
        f"own. It disagrees with the model on {a['flagged']} sentences. {a['wrong_and_flagged']} "
        f"of the model's {a['wrong']} wrong sentences are among them. On {a['both_wrong']} "
        f"sentences both are wrong, and on {a['same_mistake']} they make the same mistake.",
        "",
        "## Requests, all",
        "",
        "Intervals resample whole source sentences, because requests built from one sentence stand "
        "or fall together.",
        "",
        *request_table(summary["requests"]["all"]),
        "",
        "## Requests, the subset the model also judged",
        "",
        *(request_table(judged) if judged else ["Not yet run."]),
        "",
        "## Edited sentences",
        "",
        *(mutation_table(summary["mutations"]) if summary["mutations"] else ["Not yet run."]),
        "",
        "## Solver checks on the compiled rules",
        "",
        "| Policy | Problems in the reference rules | Also found in the compiled rules | Missed "
        "| Extra, caused by a wrong translation |",
        "| --- | --- | --- | --- | --- |",
    ]
    for policy, c in summary["checks"].items():
        cells = [len(c[k]) for k in ("real", "found", "missed", "caused_by_translation")]
        out.append(f"| {load_domain(policy).title} | {' | '.join(map(str, cells))} |")
    extra = [
        f"{policy} {kind} {about}"
        for policy, c in summary["checks"].items()
        for kind, about in c["caused_by_translation"]
    ]
    out += ["", f"Extra findings: {'; '.join(extra) or 'none'}."]
    out += ["", "## Every wrong sentence", ""]
    for r in summary["sentences"]:
        if r["right"]:
            continue
        got = "; ".join(r["rules"]) or f"{r['status']} ({r['why']})"
        want = "; ".join(r["reference"]) or f"cannot_enforce ({r['reference_why']})"
        out += [
            f"- **{r['policy']} S{r['sentence']}, {r['kind']}.** {r['text']}",
            f"  - Compiled: `{got}`",
            f"  - Reference: `{want}`",
            f"  - Pattern parser read it the same way: {'yes' if r['parser_agrees'] else 'no'}",
        ]
        if example := r["examples"].get("wrongly_allowed"):
            out.append(f"  - Wrongly allowed, for example: `{json.dumps(example)}`")
    out += repair_lines(summary)
    out += [
        "",
        "## Which mistakes matter",
        "",
        "Wrongly allowed requests in that policy, before and after correcting one sentence.",
        "",
        "| Corrected sentence | Before | After |",
        "| --- | --- | --- |",
    ]
    for b in summary["blame"]:
        out.append(f"| {b['policy']} S{b['sentence']} | {b['before']} | {b['after']} |")
    out += ["", "## Every edit that went wrong", ""]
    for m in summary["mutations"]:
        if not m["right"]:
            got = "; ".join(m["rules"]) or m["status"]
            out += [
                f"- **{m['id']}** {m['text']}",
                f"  - Compiled: `{got}`",
                f"  - Reference: `{'; '.join(m['reference'])}`",
            ]
    out += ["", "## Development", "", "Only the travel policy was used for tuning. "]
    out[-1] += "The final prompt ran while the Mac was sleeping on and off, so its durations were "
    out[-1] += "removed from the stored rows. No duration from that run is used anywhere."
    out.append("")
    for d in summary["development"]:
        wrong = ", ".join(f"S{n}" for n in d["wrong"]) or "none"
        right = d["sentences"] - len(d["wrong"])
        out.append(f"- {d['try']}: {right} of {d['sentences']} right. Wrong: {wrong}.")
    out += ["", "## Cost", "", "| Run | Model calls | Output tokens | Seconds | Load average |"]
    out.append("| --- | --- | --- | --- | --- |")
    for name, c in cost.items():
        load = " to ".join(map(str, c["load_average"]))
        out.append(
            f"| {name} | {c['model_calls']} | {c['output_tokens']} | {c['seconds']} | {load} |"
        )
    out += ["", "The machine was shared with other jobs, so the seconds are rough.", ""]
    return "\n".join(out)


def write_pages(model: str, sentences: list[dict[str, Any]]) -> None:
    for policy in TEST_POLICIES:
        scored = [r for r in sentences if r["policy"] == policy]
        html = page.render(load_domain(policy), run.load_translations(model, policy), scored)
        (RESULTS / f"review-{policy}.html").write_text(html)


def write(model: str) -> dict[str, Any]:
    summary = build(model)
    (RESULTS / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    (RESULTS / "RESULTS.md").write_text(results_page(summary))
    write_pages(model, summary["sentences"])
    readme = ROOT / "README.md"
    text = readme.read_text()
    if BEGIN in text:
        head, rest = text.split(BEGIN, 1)
        tail = rest.split(END, 1)[1]
        readme.write_text(f"{head}{BEGIN}\n{readme_block(summary)}\n{END}{tail}")
    return summary
