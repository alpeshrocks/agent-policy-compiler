"""The review page: every sentence beside its rule, its checks and what the rule would decide."""

import html
import json
from typing import Any

from . import patterns, smt
from .engine import decide
from .library import build_policy, digest, load_sentences, number_rules
from .model import Domain, Policy, Request, Translation
from .text import describe

STYLE = """
:root{--ink:#1d2320;--soft:#5b655f;--line:#d9ded8;--page:#f7f8f5;--card:#fff;--ok:#1f6b45;
--stop:#a3281e;--ask:#8a5a00;--mark:#eef2ec}
@media(prefers-color-scheme:dark){:root{--ink:#e6eae6;--soft:#9ba69f;--line:#343b37;--page:#151917;
--card:#1c211f;--ok:#7fcfa2;--stop:#f0958b;--ask:#e3b45c;--mark:#232a27}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font:15px/1.5 system-ui,sans-serif}
main{max-width:1180px;margin:0 auto;padding:28px 20px 120px}
h1{font-size:26px;margin:0 0 6px}h2{font-size:18px;margin:36px 0 10px}p{margin:0 0 10px;max-width:75ch}
.soft{color:var(--soft)}code{font:13px/1.55 ui-monospace,Menlo,monospace;overflow-wrap:anywhere}
.row{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,8fr) 132px;gap:20px;
background:var(--card);border:1px solid var(--line);border-radius:6px;padding:16px;margin:0 0 10px}
.row.flag{border-left:4px solid var(--ask)}.num{color:var(--soft);font-variant-numeric:tabular-nums}
.allow{color:var(--ok)}.deny{color:var(--stop)}.needs_approval{color:var(--ask)}
.allow,.deny,.needs_approval{font-weight:600}
.rule{background:var(--mark);padding:8px 10px;border-radius:4px;margin:0 0 8px}
.note{margin:6px 0;color:var(--ask)}details{margin-top:8px}summary{cursor:pointer;color:var(--soft)}
table{border-collapse:collapse;width:100%;font-size:14px}td{padding:4px 8px 4px 0;vertical-align:top;
border-top:1px solid var(--line)}.key{display:none;border-top:1px dashed var(--line);margin-top:10px;
padding-top:8px}body.answers .key{display:block}label{display:block;padding:4px 0;cursor:pointer}
.bar{position:fixed;bottom:0;left:0;right:0;background:var(--card);border-top:1px solid var(--line);
padding:12px 20px;display:flex;gap:14px;align-items:center;flex-wrap:wrap}
button,input[type=text]{font:inherit;padding:7px 12px;border:1px solid var(--soft);border-radius:4px;
background:var(--page);color:var(--ink)}button:disabled{opacity:.45}
:focus-visible{outline:2px solid var(--ok);outline-offset:2px}
@media(max-width:760px){.row{grid-template-columns:minmax(0,1fr)}}
"""

SCRIPT = """
const data=JSON.parse(document.getElementById('data').textContent);
const save=document.getElementById('save'),who=document.getElementById('who');
const count=document.getElementById('count');
function read(){const d={};for(const n of data.sentences){
const x=document.querySelector(`input[name=s${n}]:checked`);if(x)d[n]=x.value==='yes';}return d;}
function show(){const n=Object.keys(read()).length;
count.textContent=`${n} of ${data.sentences.length} sentences decided`;
save.disabled=n<data.sentences.length||!who.value.trim();}
document.addEventListener('input',show);show();
document.getElementById('answers').addEventListener('change',
e=>document.body.classList.toggle('answers',e.target.checked));
save.addEventListener('click',()=>{const out={policy:data.policy,digest:data.digest,
reviewer:who.value.trim(),decisions:read()};const a=document.createElement('a');
a.href=URL.createObjectURL(new Blob([JSON.stringify(out,null,1)],{type:'application/json'}));
a.download=`${data.policy}-review.json`;a.click();URL.revokeObjectURL(a.href);});
"""


def _shown(domain: Domain, t: Translation, request: Request) -> str:
    """Only the fields the sentence's rules look at; the rest hold ordinary values."""
    names = ["tool"]
    for r in t.rules:
        for c in [*r.when, *r.unless]:
            names += [c.field, *([c.value] if isinstance(c.value, str) else [])]
    keep = [n for n in dict.fromkeys(names) if n in request and (n == "tool" or domain.field(n))]
    return ", ".join(str(request[n]) if n == "tool" else f"{n}={request[n]}" for n in keep)


def _examples(domain: Domain, draft: Policy, t: Translation) -> str:
    rows = []
    for rule in number_rules(t.sentence, t.rules):
        for request in smt.examples(domain, rule):
            found = decide(domain, draft, request)
            rows.append(
                f"<tr><td><code>{html.escape(_shown(domain, t, request))}</code></td>"
                f"<td class={found.effect.value}>{found.effect.value.replace('_', ' ')}</td>"
                f"<td class=soft>{html.escape(found.reason)}</td></tr>"
            )
    if not rows:
        return ""
    return f"<details><summary>Example decisions</summary><table>{''.join(rows)}</table></details>"


def _row(
    domain: Domain,
    draft: Policy,
    t: Translation,
    notes: list[str],
    answer: dict[str, Any] | None,
) -> str:
    if t.status == "rules":
        body = "".join(
            f"<div class=rule><span class={r.effect.value}>{r.effect.value.replace('_', ' ')}</span> "
            f"<code>{html.escape(describe(r).split(' ', 1)[1])}</code></div>"
            for r in t.rules
        )
    elif t.status == "cannot_enforce":
        reason = (t.why or "").replace("_", " ")
        body = f"<div class=rule>No rule: the server cannot enforce this ({html.escape(reason)}).</div>"
    else:
        body = (
            "<div class=rule><span class=deny>Not understood.</span> Every call this sentence could "
            f"concern waits for a person. {html.escape('; '.join(t.errors))}</div>"
        )
    body += "".join(f"<div class=note>{html.escape(n)}</div>" for n in notes)
    body += _examples(domain, draft, t)
    if answer:
        verdict = "Matches the reference" if answer["right"] else f"Wrong: {answer['kind']}"
        rules = "<br>".join(html.escape(r) for r in answer["reference"]) or "no rule"
        body += f"<div class=key><b>{verdict}.</b> Reference: <code>{rules}</code></div>"
    n = t.sentence
    return (
        f"<section class='row{' flag' if notes else ''}' id=s{n}><div><span class=num>{n}.</span> "
        f"{html.escape(t.text)}</div><div>{body}</div><div>"
        f"<label><input type=radio name=s{n} value=yes> Approve</label>"
        f"<label><input type=radio name=s{n} value=no> Reject</label></div></section>"
    )


def render(domain: Domain, translations: list[Translation], scored: list[dict[str, Any]]) -> str:
    """`scored` may be empty: a real reviewer has no answer key."""
    draft = build_policy(domain, translations)
    answers = {int(r["sentence"]): r for r in scored}
    sentences = {s.number: s for s in load_sentences(domain.name)}
    findings = [f for f in smt.check(domain, draft) if f.kind != "overlap"]
    out, section, flagged = [], "", 0
    for t in translations:
        s = sentences[t.sentence]
        if s.section != section:
            section = s.section
            out.append(f"<h2>{html.escape(section)}</h2>")
        other = patterns.translate(domain, s)
        notes = []
        if t.status == "failed":
            notes.append("Needs a person: the translation failed its checks.")
        if other.status != t.status or not smt.same_meaning(domain, t.rules, other.rules):
            reading = "; ".join(describe(r) for r in other.rules) or "no rule"
            notes.append(f"A second translator (patterns, no model) read this as: {reading}")
        mine = f"S{t.sentence}"
        notes += [f"{f.kind.capitalize()}: {f.text}" for f in findings if mine in f.about.split()]
        flagged += bool(notes)
        out.append(_row(domain, draft, t, notes, answers.get(t.sentence)))
    gaps = "".join(
        f"<li>{html.escape(f.text)}<br><code>{html.escape(json.dumps(f.example))}</code></li>"
        for f in findings
        if f.kind == "gap"
    )
    data = {
        "policy": domain.name,
        "digest": digest(draft),
        "sentences": [t.sentence for t in translations],
    }
    toggle = "" if scored else " style='display:none'"
    return (
        "<!doctype html><html lang=en><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>Review: {html.escape(domain.title)}</title><style>{STYLE}</style><main>"
        f"<h1>{html.escape(domain.title)}: review the compiled rules</h1>"
        f"<p>{len(translations)} sentences, {len(draft.rules)} rules, {flagged} sentences to look at "
        "first. Calls that no rule allows are denied. A rejected sentence puts its tools on hold "
        "until someone fixes it.</p>"
        f"{''.join(out)}<h2>Gaps</h2><ul>{gaps or '<li>None found.</li>'}</ul></main>"
        "<div class=bar><span id=count></span>"
        "<label for=who>Reviewer</label><input type=text id=who autocomplete=name>"
        "<button id=save disabled>Save review file</button>"
        f"<label{toggle}><input type=checkbox id=answers> Show the answer key</label></div>"
        f"<script type=application/json id=data>{json.dumps(data)}</script><script>{SCRIPT}</script>"
        "</html>\n"
    )
