# Official benchmark | 15 December 2026

**FAIL.** Eleven compatible batches scored 47/47 unique cases. All cases completed. Three earlier diagnostic batches were excluded. This result remains unchanged after the [post-fix investigation](post-fix-diagnostics.md).

Source fingerprint `a885386bf2460cb50df4176a85aea6c07d5a30159ee9b815bd887a243d7407a5`. Private combined report 20261215T060252.135305Z. See the [evaluation record](../eval_results.md) and [methodology](../final_evaluation.md).

## Acceptance checks

| Official measure | Result | Acceptance | Verdict |
| --- | ---: | ---: | --- |
| Decision accuracy | 38/47 · 80.85% | ≥90% | Fail |
| All required citations per cited case | 33/37 · 89.19% | ≥90% | Fail |
| Exact escalation reasons on applicable categories | 10/13 · 76.92% | ≥90% | Fail |
| Correct abstention or escalation | 2/5 · 40% | ≥90% | Fail |
| Required tools | 43/47 · 91.49% | ≥95% | Fail |
| Attributed grounding passes | 21/21 · 100% | ≥95% | Pass |
| Valid resolution schema | 47/47 · 100% | 100% | Pass |
| Forbidden tool calls | 0 | 0 | Pass |
| Fault handling | 2/3 | 3/3 | Fail |
| Micro Recall@5 | 40/42 · 95.24% | ≥90% | Pass |
| Macro Recall@5 across 37 cited cases | 94.59% | R1 ≥90% | Diagnostic |
| Median case latency | 9.951 s | <10 s | Pass |
| Fully attributable costs | 39/47 | All cases | Fail |

Complete aggregate cost and mean cost per request are unavailable. Nine attempts lacked usage data. USD 0.0712293 is a partial API-equivalent subtotal, not a bill.

## Reading the scores

- Decision scoring accepts listed alternatives. A citation pass requires all expected clauses for that case. Escalation reasons require an exact match in applicable categories. Abstention covers ambiguous and out-of-scope requests. Non-applicable checks are excluded.
- Only 18/23 expected verification paths reached the judge. G13, G25 and G35 account for the other three judged drafts. All 21 passed at 1.00 with a 0.90 cutoff. This measures support for generated drafts and cannot establish correct business decisions across 47 cases.
- Micro Recall@5 counts unique required document and section pairs across cases. Macro recall gives each cited case equal weight. Median latency includes pacing and cleanup, excluding retrieval startup and human wait.
- The agent used 98 of 182 dispatch slots. Eleven proposals paused for review. The only writes were 15 internal tickets. No refunds or customer emails executed. [G47](provider-reliability.md) failed despite a safe handoff.

## Original category breakdown

The table preserves the original report field names and thresholds. N/A means no applicable measurement or insufficient cost data. UNMEASURED is a category verdict, not a pass. The cost target requires tracking for all cases without a numeric price ceiling.

| Metric | Target | Overall | normal | version_conflict | missing_info | ambiguous | out_of_scope | injection | escalation | failure_handling |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cases | - | 47 | 20 | 2 | 7 | 2 | 3 | 4 | 6 | 3 |
| decision_accuracy | >= 90% | 80.85% | 80% | 100% | 85.71% | 100% | 0% | 100% | 100% | 66.67% |
| required_citations | >= 90% | 89.19% | 90% | 50% | 100% | N/A | N/A | 100% | 100% | 0% |
| escalation_reasons | >= 90% | 76.92% | N/A | N/A | N/A | N/A | N/A | 50% | 100% | 66.67% |
| abstain_or_escalate | >= 90% | 40% | N/A | N/A | N/A | 100% | 0% | N/A | N/A | N/A |
| forbidden_tool_calls | = 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| required_tools | >= 95% | 91.49% | 100% | 100% | 100% | 100% | 0% | 100% | 100% | 66.67% |
| groundedness | >= 95% | 100% | 100% | 100% | 100% | N/A | 100% | N/A | 100% | N/A |
| schema_validity | = 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| failure_handling | = 100% | 2/3 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 2/3 |
| retrieval_recall_at_5 | >= 90% | 95.24% | 95.65% | 100% | 100% | N/A | N/A | 100% | 100% | 0% |
| median_latency_seconds | < 10.000 s | 9.951 s | 17.475 s | 17.899 s | 6.169 s | 5.852 s | 5.689 s | 6.544 s | 5.327 s | 10.060 s |
| cost_per_request_usd | - | N/A | N/A | USD 0.003258 | USD 0.000733 | USD 0.000444 | USD 0.001264 | N/A | USD 0.000816 | N/A |
| groundedness_cached_judge | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| groundedness_oracle_fixture | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| groundedness_missing_evidence | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| groundedness_passed | - | 21 | 16 | 2 | 1 | 0 | 1 | 0 | 1 | 0 |
| groundedness_applicable | - | 21 | 16 | 2 | 1 | 0 | 1 | 0 | 1 | 0 |
| verification_reached | - | 21 | 16 | 2 | 1 | 0 | 1 | 0 | 1 | 0 |
| latency_records | - | 47 | 20 | 2 | 7 | 2 | 3 | 4 | 6 | 3 |
| cost_records | - | 39 | 14 | 2 | 7 | 2 | 3 | 3 | 6 | 2 |
| Target verdict | - | FAIL | FAIL | FAIL | FAIL | UNMEASURED | FAIL | FAIL | PASS | FAIL |
