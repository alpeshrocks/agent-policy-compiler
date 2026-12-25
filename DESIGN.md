# Design notes

## The rule language is small on purpose

A rule has an effect, a list of tools, conditions that must all hold, and an optional exception. There is no "or", no nesting and no arithmetic. A sentence that needs "or" becomes two rules.

- **Why not Cedar or Rego?** Both papers this project builds on compile to Cedar, and a real deployment should use a maintained engine. A tiny language made two things easy here: the whole evaluator can be read in a minute, and Z3 can answer questions about every possible request rather than a sample.
- **Every fact must be present.** A request with a missing, unknown or mistyped field is denied before any rule is read. This keeps "unknown" out of the logic.
- **Strictest wins.** Deny beats needs-approval, which beats allow. No match is a denial. "Needs approval" also works as a conditional permission, because "refunds over $500 need approval" plainly means they are possible.

## The model writes one line, not nested JSON

In the first version the model filled in a nested JSON structure. Most of the output was brackets and spaces, about 110 tokens per rule. Now it writes one line of text, such as `deny issue_refund when days_since_payment > 90 unless duplicate_payment == true`. A strict parser turns that into the typed JSON that is stored and enforced. The same line is what the reviewer reads.

The older constrained form could never name a field that does not exist. The text form can, so the validator catches it and sends it back.

## What the checks can and cannot catch

Before a rule is accepted, code checks the names, the types, the approver, and that the numbers in the rule are exactly the numbers in the sentence. The model gets at most two chances to repair an answer. After that the sentence is marked "not understood" and every tool it could concern stops being allowed automatically.

These checks catch rules that are malformed. They cannot catch a rule that is well formed and means something else. That is what the reference rules measure, and why a person has to approve the result.

## Repair turned out to be a risk

The repair step was meant to fix typing mistakes. On the test policies it turned two failed answers into accepted wrong ones. In one, the model had written `dataset != null` for a sentence that contained no rule at all. The error listed the valid values, so it listed them all, and the check passed.

An error message tells the model how to pass the check, not whether it should be writing a rule. A failed first answer is itself a sign that the sentence is hard, and the compiler throws that sign away. The review page should show it. I left the compiler as it was, because changing it now would mean tuning on the test set.

## Being right is decided by a solver

Two rule sets count as the same only if Z3 finds no request that they treat differently. This avoids marking `amount < 101` wrong when the reference says `amount <= 100`, and it does not depend on which requests were sampled. The sampled requests show how much each mistake matters.

One test feeds the same requests to the evaluator and to its Z3 copy, because proofs about a copy are worthless if the copy differs.

## Which overlaps count as conflicts

Exceptions are normal in a policy: "agents may refund up to $100" and "no refunds on flagged accounts" overlap, and nobody would call that a conflict. An overlap is reported as a conflict only when the stricter rule tests nothing that the looser rule does not already mention. "Team leads may refund up to $500" against "every refund above $200 needs approval" fits, because both sentences are about the amount.

This misses some. "Finance managers may issue refunds of any size" contradicts the $200 sentence, but the word "any" leaves no condition behind, so the pair is listed only as an overlap. Run `policyc check refunds --all` to see those.

## Sign-off

The review file is tied to a hash of the exact rules shown. A rejected permission is dropped. A rejected restriction stays in force and its tools go on hold, because removing it could only make the policy looser. The server refuses a file whose rules changed after approval.

## What I would do next

- Hold any sentence whose first answer was a rule and whose last answer was "cannot enforce", then test that on new policies.
- Mark repaired sentences on the review page, and repair only spelling and format, never values.
- Have a person check the reference rules, which an AI assistant wrote along with the policies.
- Try real policies written by other people.
- Give the model the whole section, so that sentences can refer to each other.
- Export approved rules to Cedar.
