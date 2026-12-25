# agent-policy-compiler

Turns a written company policy into rules that a server enforces on an AI agent's tool calls, and measures how often the translation is wrong.

![The review page flags a background sentence that the model turned into permission for everyone](docs/review.png)

*The second translator disagreed and the solver found a conflict, so this sentence is marked. Nothing in the rule itself looks malformed.*

## What I found

A policy compiled by a 7B model needs a person to check it before it is used. The model read 51 of 58 sentences correctly, but its mistakes let through 98 of the 661 test requests that should have been denied or sent to a person.

<!-- results:begin -->
| Policy | Sentences | Right | 95% interval | Too loose | Too strict | Other wrong |
| --- | --- | --- | --- | --- | --- | --- |
| Refunds and credits | 19 | 18 | 75% to 99% | 1 | 0 | 0 |
| Data access | 19 | 15 | 57% to 91% | 3 | 0 | 1 |
| Purchasing | 20 | 18 | 70% to 97% | 0 | 0 | 2 |
| All | 58 | 51 | 77% to 94% | 4 | 0 | 3 |

| Method | Right | Wrongly allowed | 95% interval | Wrongly denied | 95% interval | Correctly allowed with no person | Wrongly sent to a person |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Compiled rules | 646 of 793 | 98 of 661 | 7% to 24% | 0 of 262 | 0% to 7% | 104 of 132 | 49 |
| Compiled rules, unenforceable sentences on hold | 542 of 793 | 0 of 661 | 0% to 7% | 0 of 262 | 0% to 7% | 0 of 132 | 251 |
| Compiled rules, no repair (added after seeing the results) | 629 of 793 | 0 of 661 | 0% to 7% | 0 of 262 | 0% to 7% | 11 of 132 | 164 |
| Pattern parser, no model | 714 of 793 | 25 of 661 | 2% to 7% | 47 of 262 | 8% to 30% | 106 of 132 | 7 |
| Compiled rules and parser must agree | 639 of 793 | 18 of 661 | 1% to 6% | 0 of 262 | 0% to 7% | 104 of 132 | 136 |
| Deny everything | 531 of 793 | 0 of 661 | 0% to 7% | 262 of 262 | 93% to 100% | 0 of 132 | 0 |
<!-- results:end -->

The first table compares each compiled sentence with a reference rule written before any model was run. The second runs 793 generated requests through both.

- One bad sentence did most of the damage. "These rules apply to every person and every automated agent that touches company data" became permission for everyone to read, export and delete data. Correcting that sentence alone removes 76 of the 98 wrongly allowed requests.
- Asking the model to fix its answer did more harm than good. Four sentences needed repair: one came out right, one was put on hold, and the other two were accepted and wrong, including the one above. The error message said a value was invalid, so the model found a valid value instead of noticing that there was no rule to write.
- Dropping repair is safe but nearly useless. If every failed first answer goes to a person, no request is wrongly allowed, but only 11 of the 132 requests that should pass still pass on their own. I added this comparison after seeing the results.
- The simple parser won on requests. A pattern matcher with no model got 714 of 793 requests right, against 646 for the compiled rules. It read fewer sentences correctly, 46 of 58, but its mistakes blocked more than they let through. The same author wrote the policies and its word lists, which helps it.
- Disagreement between the two was a good warning. The model and the parser disagreed on 15 sentences, and all 7 of the model's wrong sentences were among them. Letting a request through only when both agree cuts wrongly allowed requests from 98 to 18, but the number wrongly sent to a person rises from 49 to 136.
- A model judging each request directly did no better. On the 117 requests it was given, reading the prose every time got 83 right, against 94 for the compiled rules and 93 for the parser. It wrongly allowed 9 of 78 and the compiled rules 10 of 78, which is too close to separate.
- Edits to the prose carried through. The edits changed limits, swapped "must not" and "may", and removed exceptions in 22 sentences. Where the original had compiled correctly, all 18 new rules were exactly right. Where it had not, only 1 of 4 was.

Every wrong sentence is listed in [results/RESULTS.md](results/RESULTS.md) with an example request.

## Quick start

You need [uv](https://docs.astral.sh/uv/). The demo and the tests use recorded model answers, so they work offline.

```bash
make setup
make demo      # prose, rules, solver checks, sign-off, server, three decisions
make check     # ruff, mypy, pytest
make results   # score the stored answers again and rewrite every number above
```

Open `results/review-refunds.html` to see what a reviewer sees. "Save review file" gives you a JSON file, and these two commands turn it into a running server:

```bash
uv run policyc approve refunds-review.json --out approved.json
uv run policyc serve approved.json --port 8730
```

To run the model again you need [Ollama](https://ollama.com) with `qwen2.5-coder`. Delete the files in `results/raw/` first, because runs carry on from what is there.

```bash
make run results
```

## How it works

```mermaid
flowchart LR
    P[Numbered policy] -->|one sentence| M[Local 7B model]
    M --> V{Checks: names, types, numbers}
    V -->|errors, at most 2 repairs| M
    V -->|still wrong| H[Hold: a person decides]
    V --> R[Typed rules, each linked to its sentence]
    V -->|cannot enforce| L[Listed for a person]
    R --> Z[Z3: conflicts, unreachable rules, gaps]
    Z --> W[Review page]
    H --> W
    L --> W
    W -->|signed off, tied to a hash| S[Server decides each tool call]
```

Rules are small and typed, for example `deny issue_refund when days_since_payment > 90 unless duplicate_payment == true`. The effect is allow, deny or needs-approval, and each rule is stored as JSON with the number of the sentence it came from.

The server has no model in it. The strictest matching rule wins. A request that matches nothing is denied, and so is one with a missing or unknown field.

The checks send a rule back if it contains a number that is not in the sentence, or leaves one out. After two failed repairs, every tool the sentence could concern stops being allowed automatically.

Z3 looks at every possible request, and each conflict, unreachable rule and gap it reports comes with a concrete request that shows it. A person then signs off. The server refuses drafts, and it refuses rules that were edited after approval.

## How it was tested

- There are three invented policies with 58 sentences, on refunds, data access and purchasing. Some sentences are vague, some contradict each other, and some depend on facts the server does not have.
- The policies, reference rules, requests and edits were frozen before the first model call, and `make frozen` checks their hashes. Where a sentence has more than one fair reading, each accepted reading was written down in advance.
- Tuning used a fourth policy. The prompt and the answer format were revised in one round, after seeing its 12 travel sentences, and the score there went from 8 to 12. The compiler and both baselines were then frozen, and each test sentence was compiled once at temperature 0.
- A sentence counts as right only if Z3 finds no request that the two rules treat differently.
- The requests sit on the limits. They are built from the reference rules, with values just below, on and just above each number. Intervals resample whole sentences, because requests built from one sentence fail together.
- The scorer is tested too. Feeding it the reference rules must give a perfect score, and removing one rule must show up as "too loose".

Model: `qwen2.5-coder` 7B through Ollama, on an Apple M3 with 16 GB that was shared with other jobs.

## Limits and failures seen

- An AI wrote the test, and no person has checked it. Claude, the coding assistant used to build this repository, wrote the policy texts, the reference rules, the edits, the request generator and the parser. The 7B model being tested wrote none of them. If a reference rule is wrong, the scores are wrong too.
- The numbers are small. 58 sentences can only show large effects, and the finding about repair rests on four sentences.
- The review page marks a lot. Counting solver findings as well as disagreement, it marks 34 of the 58 sentences, and one wrong sentence can mark its neighbours as redundant.
- Request counts depend on the generator. They show which mistakes matter, not how often an agent would hit them.
- The model can give up quietly. After one failed answer it called the 90-day refund limit impossible to enforce, and the restriction was gone. A sentence that starts as a rule and ends as "cannot enforce" should go on hold. That fix is not made here, because the problem was found on the test set.
- It swaps facts: "When a customer is in distress" became "has an open ticket".
- The judging prompt was not tuned, so that baseline may be a little unlucky.
- The conflict check misses some cases. It treats "finance managers may issue refunds of any size" as an exception, although it contradicts another sentence. See [DESIGN.md](DESIGN.md).
- Sentences are read alone, so a rule that refers to another sentence would not work.
- The server is a demo. It trusts the facts it is sent, has no sign-in, and does not collect approvals.

## Credits

- [Compiling Natural Language Governance into Executable Enforcement Systems for AI Agents](https://arxiv.org/abs/2612.29911) (Shahriar and others) does this at far larger scale, with 12,000 policies compiled to Cedar by a much stronger model. It reports 92.6% correct decisions, and 69% of the wrong ones were requests wrongly allowed, which is why this project keeps the two kinds of error apart. It also compares against a model that judges each request itself.
- [Autoformalization of Agent Instructions into Policy-as-Code](https://arxiv.org/abs/2606.26649) (Mondl, Maisel and Brock) uses a generator and critic loop that also compiles to Cedar and flags empty and conflicting policies.
- [Prose2Policy](https://arxiv.org/abs/2603.15799) (Gupta and Sreenivasamurthy) compiles access policies to Rego. It is an unrelated project with a similar name.
- [Z3](https://github.com/Z3Prover/z3) answers the "for every request" questions.
- The question came from [enterprise-ops-agent](https://github.com/alpeshrocks/enterprise-ops-agent), where rules written only in the prompt were broken 8 times in 27 tasks, and the same rules enforced by the server were never broken.

See [DESIGN.md](DESIGN.md) for the reasoning. MIT licence.
