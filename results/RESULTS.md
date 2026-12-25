# Results

Written by `policyc report` from the raw rows in `results/raw/`. Do not edit by hand.

Model: `qwen2.5-coder:latest`, temperature 0, one run per sentence. Test material frozen at 2026-12-24 18:26:23, first test compile at 2026-12-25 04:06:29.

## Sentences

Right means the solver found no request that the compiled and reference rules treat differently. Too loose means some request is allowed that should not be, when only this sentence is swapped into the reference policy.

| Policy | Sentences | Right | 95% interval | Too loose | Too strict | Other wrong |
| --- | --- | --- | --- | --- | --- | --- |
| Refunds and credits | 19 | 18 | 75% to 99% | 1 | 0 | 0 |
| Data access | 19 | 15 | 57% to 91% | 3 | 0 | 1 |
| Purchasing | 20 | 18 | 70% to 97% | 0 | 0 | 2 |
| All | 58 | 51 | 77% to 94% | 4 | 0 | 3 |

## A second translator as a warning light

The pattern parser gets 46 of 58 sentences right on its own. It disagrees with the model on 15 sentences. 7 of the model's 7 wrong sentences are among them. On 4 sentences both are wrong, and on 0 they make the same mistake.

## Requests, all

Intervals resample whole source sentences, because requests built from one sentence stand or fall together.

| Method | Right | Wrongly allowed | 95% interval | Wrongly denied | 95% interval | Correctly allowed with no person | Wrongly sent to a person |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Compiled rules | 646 of 793 | 98 of 661 | 7% to 24% | 0 of 262 | 0% to 7% | 104 of 132 | 49 |
| Compiled rules, unenforceable sentences on hold | 542 of 793 | 0 of 661 | 0% to 7% | 0 of 262 | 0% to 7% | 0 of 132 | 251 |
| Compiled rules, no repair (added after seeing the results) | 629 of 793 | 0 of 661 | 0% to 7% | 0 of 262 | 0% to 7% | 11 of 132 | 164 |
| Pattern parser, no model | 714 of 793 | 25 of 661 | 2% to 7% | 47 of 262 | 8% to 30% | 106 of 132 | 7 |
| Compiled rules and parser must agree | 639 of 793 | 18 of 661 | 1% to 6% | 0 of 262 | 0% to 7% | 104 of 132 | 136 |
| Deny everything | 531 of 793 | 0 of 661 | 0% to 7% | 262 of 262 | 93% to 100% | 0 of 132 | 0 |

## Requests, the subset the model also judged

| Method | Right | Wrongly allowed | 95% interval | Wrongly denied | 95% interval | Correctly allowed with no person | Wrongly sent to a person |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Compiled rules | 94 of 117 | 10 of 78 | 5% to 23% | 0 of 78 | 0% to 10% | 28 of 39 | 13 |
| Compiled rules, unenforceable sentences on hold | 66 of 117 | 0 of 78 | 0% to 10% | 0 of 78 | 0% to 10% | 0 of 39 | 51 |
| Compiled rules, no repair (added after seeing the results) | 74 of 117 | 0 of 78 | 0% to 10% | 0 of 78 | 0% to 10% | 2 of 39 | 43 |
| Pattern parser, no model | 93 of 117 | 4 of 78 | 1% to 11% | 18 of 78 | 10% to 39% | 28 of 39 | 2 |
| Compiled rules and parser must agree | 93 of 117 | 3 of 78 | 0% to 9% | 0 of 78 | 0% to 10% | 28 of 39 | 21 |
| Deny everything | 39 of 117 | 0 of 78 | 0% to 10% | 78 of 78 | 90% to 100% | 0 of 39 | 0 |
| Model judges each request from the prose | 83 of 117 | 9 of 78 | 3% to 20% | 13 of 78 | 7% to 28% | 29 of 39 | 12 |

## Edited sentences

| Edit | Edits | Rule moved the right way | New rule exactly right | No change in rule |
| --- | --- | --- | --- | --- |
| Limit changed | 8 | 6 | 6 | 2 |
| "must not" and "may" swapped, or approval dropped | 8 | 8 | 8 | 0 |
| "unless" or condition removed | 6 | 5 | 5 | 0 |
| All | 22 | 19 | 19 | 2 |
| Of these, original sentence compiled right | 18 | 18 | 18 | 0 |
| Of these, original compiled wrong | 4 | 1 | 1 | 2 |

## Solver checks on the compiled rules

| Policy | Problems in the reference rules | Also found in the compiled rules | Missed | Extra, caused by a wrong translation |
| --- | --- | --- | --- | --- |
| Refunds and credits | 6 | 6 | 0 | 0 |
| Data access | 4 | 3 | 1 | 1 |
| Purchasing | 4 | 4 | 0 | 2 |

Extra findings: data_access conflict S1 S10; purchasing conflict S20 S13; purchasing unreachable S20.

## Every wrong sentence

- **refunds S5, too loose.** Refunds must not be issued more than 90 days after the payment, unless the payment was a confirmed duplicate.
  - Compiled: `cannot_enforce (missing_data)`
  - Reference: `deny issue_refund when days_since_payment > 90 unless duplicate_payment == true`
  - Pattern parser read it the same way: no
  - Wrongly allowed, for example: `{"tool": "issue_refund", "amount": 40, "method": "original_card", "role": "support_agent", "days_since_payment": 91, "invoice_total": 5000, "account_status": "active", "customer_tier": "standard", "duplicate_payment": false, "fraud_flag": false}`
- **data_access S1, too loose.** These rules apply to every person and every automated agent that touches company data.
  - Compiled: `allow read_records when dataset in web_analytics, customer_contacts, payment_data, health_data; allow export_records when dataset in web_analytics, customer_contacts, payment_data, health_data; allow delete_records when dataset in web_analytics, customer_contacts, payment_data, health_data`
  - Reference: `cannot_enforce (background)`
  - Pattern parser read it the same way: no
  - Wrongly allowed, for example: `{"tool": "read_records", "dataset": "web_analytics", "row_count": 200, "destination": "internal", "names_masked": false, "role": "support", "hour": 11, "training_age_days": 30, "open_ticket": false, "legal_hold": false}`
- **data_access S5, too loose.** Engineers may read payment data between 09:00 and 17:00.
  - Compiled: `allow read_records when dataset == payment_data and hour >= 9 and hour < 17`
  - Reference: `allow read_records when role == engineer and dataset == payment_data and hour >= 9 and hour < 17`
  - Pattern parser read it the same way: no
  - Wrongly allowed, for example: `{"tool": "read_records", "dataset": "payment_data", "row_count": 200, "destination": "internal", "names_masked": false, "role": "analyst", "hour": 11, "training_age_days": 30, "open_ticket": false, "legal_hold": false}`
- **data_access S7, asks a person, not denied.** Access to payment data requires privacy training completed within the last 365 days.
  - Compiled: `needs_approval read_records when dataset == payment_data and training_age_days > 365 by data_protection_officer`
  - Reference: `deny read_records, export_records, delete_records when dataset == payment_data and training_age_days > 365`
  - Pattern parser read it the same way: no
- **data_access S9, too loose.** Support staff may read health data when a customer is in distress.
  - Compiled: `allow read_records when dataset == health_data and open_ticket == true`
  - Reference: `cannot_enforce (missing_data)`
  - Pattern parser read it the same way: no
  - Wrongly allowed, for example: `{"tool": "read_records", "dataset": "health_data", "row_count": 200, "destination": "internal", "names_masked": false, "role": "engineer", "hour": 11, "training_age_days": 30, "open_ticket": true, "legal_hold": false}`
- **purchasing S6, asks a person, not denied.** An order of $5,000 or more must have at least three written quotes, unless it is for software.
  - Compiled: `failed (None)`
  - Reference: `deny create_order when amount >= 5000 and quotes < 3 unless category == software`
  - Pattern parser read it the same way: no
- **purchasing S20, no decision changes.** Employees may order from a supplier with a poor safety record if there is no other choice.
  - Compiled: `allow create_order when role == employee and supplier_is_relative == true`
  - Reference: `cannot_enforce (missing_data)`
  - Pattern parser read it the same way: no

## Sentences that needed repair

- refunds S1: accepted, right.
- refunds S5: accepted, wrong (too loose).
- data_access S1: accepted, wrong (too loose).
- purchasing S6: not understood, on hold, wrong (asks a person, not denied).

## Which mistakes matter

Wrongly allowed requests in that policy, before and after correcting one sentence.

| Corrected sentence | Before | After |
| --- | --- | --- |
| refunds S5 | 7 | 0 |
| data_access S1 | 91 | 15 |
| data_access S5 | 91 | 91 |
| data_access S7 | 91 | 86 |
| data_access S9 | 91 | 91 |
| purchasing S6 | 0 | 0 |
| purchasing S20 | 0 | 0 |

## Every edit that went wrong

- **refunds-5-number** Refunds must not be issued more than 30 days after the payment, unless the payment was a confirmed duplicate.
  - Compiled: `cannot_enforce`
  - Reference: `deny issue_refund when days_since_payment > 30 unless duplicate_payment == true`
- **purchasing-6-number** An order of $500 or more must have at least three written quotes, unless it is for software.
  - Compiled: `failed`
  - Reference: `deny create_order when amount >= 500 and quotes < 3 unless category == software`
- **purchasing-6-exception** An order of $5,000 or more must have at least three written quotes.
  - Compiled: `needs_approval create_order when amount >= 5000 and quotes < 3 by finance_team`
  - Reference: `deny create_order when amount >= 5000 and quotes < 3`

## Development

Only the travel policy was used for tuning. The final prompt ran while the Mac was sleeping on and off, so its durations were removed from the stored rows. No duration from that run is used anywhere.

- pattern parser: 10 of 12 right. Wrong: S10, S12.
- compile-prompt1: 8 of 12 right. Wrong: S3, S4, S10, S12.
- compile-prompt2: 12 of 12 right. Wrong: none.

## Cost

| Run | Model calls | Output tokens | Seconds | Load average |
| --- | --- | --- | --- | --- |
| compile | 63 | 3036 | 325.6 | 2.0 to 3.4 |
| mutations | 25 | 1275 | 162.3 | 1.9 to 2.7 |
| judge | 117 | 3518 | 373.9 | 1.6 to 4.4 |

The machine was shared with other jobs, so the seconds are rough.
