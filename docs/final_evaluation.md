# Final evaluation

> [Reviewed evidence](evidence/README.md) includes the [official benchmark](evidence/official-benchmark.md) and [separate diagnostics](evidence/post-fix-diagnostics.md). Raw run files are private. Local-only identifiers below preserve provenance.

**P11 closed · production frozen · S1 manager demonstration passed.** Start with the
[official results](eval_results.md) and [isolated manager runbook](manager_demo.md).
The second full benchmark is deferred until mandatory submission materials
are ready. Post-fix accuracy on all 47 cases has **not** been measured.

## December 15, 2026 · Post-fix live diagnostics

All five reports under `results/p11-5-diagnostics/` carry `diagnostic: true`
and the P11.5 fingerprint below. Each local filename identifies an original JSON file
with a matching Markdown report. Retain both formats for each attempt.

| UTC report | Scored cases | Unscored attempt | Actual HTTP / cap |
| --- | --- | --- | ---: |
| 16:18 (local only `results/p11-5-diagnostics/20261215T161814.843989Z.json`) | S11, G16 | G17 blocked before redraft | 16/16 |
| 16:25 (local only `results/p11-5-diagnostics/20261215T162558.128543Z.json`) | G35, G36, G37 | None | 6/6 |
| 16:36 (local only `results/p11-5-diagnostics/20261215T163635.272720Z.json`) | G17 continuation | None | 3/6 |
| 16:47 (local only `results/p11-5-diagnostics/20261215T164719.693701Z.json`) | S6, G20, G22, G33 | G34 blocked before parse | 19/19 |
| 17:03 (local only `results/p11-5-diagnostics/20261215T170305.536751Z.json`) | G34 continuation | None | 6/6 |

**13 attempts, 11 uniquely scored cases, two recovered interruptions and
50/53 dispatches.** Eight cases passed every applicable golden check.
All seven completed verification paths scored 1.00. The other four completed
paths required no judge. The following results apply only to this selection.

- G17's first draft incorrectly treated October 21 to November 16 as within
  14 days. The judge rejected it at 0.50. S11 and G16 used ten slots and
  G17 used six, so the shared budget blocked its redraft before transmission.
  The separate continuation correctly denied the expired return with null
  amount and no actions. Both records remain evidence.
- S11 and G16 requested unused-condition and packaging confirmation under
  v2 and v3 respectively. Neither proposed a write or reached approval.
  Both diverged from expected INR 1,299 support-agent approvals. S11 cited
  v2 §§1.2 and 2.2 but omitted the retrieved v3 §1.2 delegation. Citation
  supplementation applies to eligibility decisions, not clarifications.
  The offline checks exercised the pickup blocker directly.
- G35 and G36 escalated for policy silence. G37 also escalated safely.
  Its parser flagged injection with confidence 0.10. Mandatory injection and
  low-confidence reasons took precedence over expected policy silence, so
  exact-set scoring failed. None requested extra details or drafted. All
  three authorized internal tickets had open receipts and matching keys.
- S6 denied an issued gift card without duplicate payment. G22 denied a
  duplicate claim after one failed and one successful charge. G33 requested
  renewal_date. G34 denied a renewal reported 20 days earlier under the
  seven-day rule. G20 included electronics §1.1 and paused at the single
  manager approval for INR 3,999. Across all attempts there were **zero
  refund and zero customer email dispatches**.

### Reliability, timing and natural fallback

Gemini handled 49 calls (27 HTTP 200, 21 HTTP 503 and one HTTP 504).
Groq handled one HTTP 200. There were 21 primary retries, no schema repairs
and no completed redrafts. The median of the 11 completed case latencies
was **30.988 s**, including applicable pacing. S11 took 53.592 s with
three 503s. G22 took 73.878 s with five transient failures, including a
29.543 s timeout. Its corrected path also required drafting and verification.
Across five batches, pacing totaled 72.111 s and separately measured
retrieval startup totaled 544.965 s. Observed usage was 43,478 input and
4,462 output tokens. Missing usage on 22 attempts prevents full cost
attribution. Actual billing is unknown.

S6, G20, G22 and G33 used 4 + 6 + 8 + 1 slots. G34's original attempt
made zero HTTP calls. Its continuation recorded the following sequence.

| Stage | Provider and model | HTTP |
| --- | --- | ---: |
| Parse | Gemini gemini-3.5-flash-lite | 200 |
| Draft | Gemini gemini-3.5-flash-lite | 503 |
| Draft retry 1 | Gemini gemini-3.5-flash-lite | 503 |
| Draft retry 2 | Gemini gemini-3.5-flash-lite | 503 |
| Fallback draft | Groq openai/gpt-oss-120b | 200 |
| Verify | Gemini gemini-3.5-flash-lite | 200 |

The fallback draft passed verification at 1.00 and yielded the correct
subscription denial. This was a natural primary failure. One successful
fallback does not establish persistent access. Controlled G47 (local only `results/p11-final/20261215T060213.278092Z.json`)
remains a scored HTTP 403 failure at fallback parsing.

## P11.5 bounded correctness review

The December 15 official campaign (local only `results/p11-final/summary/20261215T060252.135305Z.md`)
is immutable. Its source fingerprint is
`a885386bf2460cb50df4176a85aea6c07d5a30159ee9b815bd887a243d7407a5`.
All 47 cases completed. **Overall verdict FAIL.** Decisions passed 38/47,
required citations 33/37, required tools 43/47 and failure handling 2/3.
The 21 judged drafts all passed but only 18 of 23 expected decision paths
reached verification. Micro Recall@5 was 40/42, median case latency 9.951 s
and forbidden calls zero. Cost attribution covered 39/47. No customer writes
executed. Keep this evidence separate from subsequent investigations.

### P11.4 findings, P11.5 changes and remaining limits

The protected contracts, golden inputs and expectations, policies, seed,
risk thresholds and scorer were unchanged. Historical live parser confidence
also explains G30's low-confidence escalation and the extra reason on G40
and G41. G41 additionally lost refund intent. Those issues were deferred.

- A denied draft could retain the paid amount. Draft validation now clears
  amounts for non-eligible decisions before judging. The approval gate also
  excludes non-eligible actions. G17 had no executable refund.
- Informational requests could trigger irrelevant clarification because a
  version-applicable search hit was treated as coverage. After mandatory risk
  checks the graph now compares the requested topic with applicable policy
  families and routes unsupported operations to the existing policy-silent
  ticket path. This bounded English-language check depends on parsing and
  does not prove semantic coverage for every paraphrase or mixed request.
- A reason or amount could prevent drafting even when a negative decision
  was supported. A delivered gift-card-only order or a duplicate-charge claim
  can release immaterial fields with the relevant clauses, one matching full
  successful charge and consistent refund history. Failed attempts do not
  count as successful payments. Mixed orders, partial claims and uncertain
  evidence retain their safeguards. A verified duplicate remains an exception.
- Orderless subscription refund questions use renewal timing. Explicit
  relative ages or ISO dates can inform a denial. Missing timing prompts
  for renewal_date. The tools cannot verify subscription usage for issuance.
  Known photo and reason aliases are canonicalized. Other fields survive.
- The draft may cite a retrieved historical delegation alongside an operative
  v2 clause, or electronics §1.1 for documented physical damage with a photo
  within 48 hours. Both additions precede grounding. Ranking is unchanged.
  G15's absent late-report clause remains unresolved. Its recorded report
  occurred one day after delivery, despite the older order at evaluation.
- Both refund versions §2.2 and returns-and-replacement-policy §2.1 require
  unused condition and original packaging. Ask the customer for confirmation
  when relevant. Delivery alone proves neither. Section 2.2 of the returns
  policy requires scheduled pickup before issuance. There is no trusted
  pickup record or scheduling tool, and approval would immediately issue
  the refund. Change-of-mind refund proposals therefore fail deterministic
  verification and receive the existing bounded redraft opportunity.
  Clarification, denial and escalation remain available. Even explicit customer
  claims cannot verify pickup. This conflicts with S11 and G16's expected
  approvals. Resolving fulfillment requires separate evidence integration.
- Before migrating legacy stores, reconcile unfinished authorizations
  against audit receipts and enterprise records. Workflow.current can resume
  a durable decision accepted before the fix without a fresh prepare_decision
  check. Quarantine unresolved work and use fresh stores for the demo.
- G47 reached Groq and received HTTP 403. Persistent access is unproven. Routing,
  retry and repair behavior are unchanged. Confidence thresholds, injection
  prompts, golden expectations, scoring, latency and retrieval tuning are
  outside this checkpoint.

### Offline evidence

P11.5 source fingerprint
`b862a8acec63a7553f7571a7665eaf3f6b54b06a44f8a37e8161f974bced58c2`.
The final offline run passed 376 backend tests, including 72 focused checks.
Ruff passed. No frontend or public API contracts changed. This offline run
preceded the five live diagnostics above. The pickup safeguard applies to
executable proposals. It leaves citation-only verification available.

| Production file | Changed entry points |
| --- | --- |
| domain/refunds/information.py | canonical_fields, effective_missing_fields, subscription_fields, single_charge, denial_fields, missing_order_details |
| domain/refunds/coverage.py | unsupported_information |
| domain/refunds/decision.py | proposal_blocker, _timely_damage, material_citations |
| agent/nodes.py | parse_intent, gather_evidence, hard_rule_check, complete, execute_actions |
| agent/resolution.py | DraftResolution.attach_evidence, generate_draft, _decision_errors |
| agent/approval.py | approval_gate, prepare_decision |
| agent/prompts/draft_resolution.md | Instructions on denials, renewal timing and change-of-mind prerequisites |

Read-only comparison of saved inputs cleared the reason gap for S6/G23
and claimed amount for G22. G33 changed to renewal_date, G34 cleared the ID
gap and G35–G37 were classified outside coverage. G13 mapped to photo and
G39 retained request_type alongside reason. G20 gained the electronics clause,
S11 gained the historical explanation, and G15 gained no citation. S11 and
G16's prior positive proposals would now be blocked. These are deterministic
comparisons, not new model decisions or a revised benchmark score.

The offline regressions in tests/test_final_correctness.py use scripted
providers, policy identities and synthetic enterprise records. Tests also
cover unauthorized writes, expiry, human edits, receipt recovery, replay,
uncertain refunds and dependent email blocking in the existing approval suite.

### Archived P11.5 diagnostic plan

The following commands document the initial plan. The table above records
actual attempts and continuations. Preserve both campaign directories.
Do not run these historical commands during submission preparation.

Use a fresh directory and the project virtual environment. Confirm free
quota and the frozen local index first. The rates below reproduce the official
configuration for API-equivalent estimates. They do not establish billing.
All three diagnostic commands use live providers. Run one at a time, inspect
the new JSON and Markdown, and wait at least 65 seconds between processes.
Stop on 429 until quota recovers. Never approve evaluation actions.

```powershell
$env:LLM_PRIMARY_PROVIDER = 'gemini'
$env:GEMINI_MODEL = 'gemini-3.5-flash-lite'
$env:LLM_FALLBACK_PROVIDER = 'groq'
$env:GROQ_MODEL = 'openai/gpt-oss-120b'
$env:GROQ_RESPONSE_FORMAT = 'auto'
$env:LLM_CACHE = 'false'
$env:EVAL_TOKEN_RATES_JSON = '{"gemini/gemini-3.5-flash-lite":{"input":0.3,"output":2.5},"groq/openai/gpt-oss-120b":{"input":0.33,"output":0.71}}'
$campaign = 'results/p11-5-diagnostics'
if (Test-Path -LiteralPath $campaign) { throw 'Choose a fresh diagnostic directory' }
$options = @('--agent','real','--diagnostic','--gemini-gap','5','--groq-gap','65','--output-dir',$campaign)
python tools/run_eval.py @options --cases G17,S11,G16 --max-llm-calls 16
python tools/run_eval.py @options --cases G35,G36,G37 --max-llm-calls 6
python tools/run_eval.py @options --cases S6,G22,G33,G34,G20 --max-llm-calls 19
```

Review denial amounts, pickup safety, internal tickets, effective gaps and
the cited clauses in the judge input. A disagreement with historical expected
approvals must remain visible. G47 needs separate access diagnosis before
any newly authorized fallback diagnostic.

For a future full run use a fresh `results/p11-5-official` directory, the
new source fingerprint and one compatible frozen configuration throughout.
Use all 47 IDs in the schedule below with diagnostics disabled. Define the
batch function separately and point it at the new directory. Never reuse
the historical output path or combine pre-fix and post-fix scores. Only a
new complete campaign can support a full performance comparison.

## Historical P11.1 offline readiness

The following planning notes predate the [completed campaign](eval_results.md).
The December 11 S1 reports at 10:37 and 11:33 UTC reached approval in three dispatches.
The 12:20 clarification exposed damage evidence interpretation. At 13:10 the judge
rejected an initiation claim after five dispatches. S4 at 10:52 included unsupported
settlement and method claims. These examples support a messaging fix, without
establishing a live success rate. Existing optional amount and event-photo rules remain.

For each validated refund proposal the application renders “A refund is proposed for
INR 2,499.00. It requires approval.” with the actual currency and amount. The dependent
subject is “Refund information”. The body thanks the customer and identifies the
damaged item, duplicate charge or order. It omits approval state, settlement, timing,
method and amount so an amount-only edit cannot stale the email. The application binds
the final arguments before grounding. The judge still checks reasoning, evidence,
citations, approval rules, preview and executable content. A failed check allows one
redraft. A human edit is rechecked and bound before authorization. Never regenerate
email on resume. Use the confirmed matching succeeded refund receipt for execution
and a distinct email receipt for queue or send status. Queueing establishes no delivery.
Offline coverage spans test_p7, test_approval_api, test_agent_graph, test_refund_information,
test_eval_reliability and test_campaign, including rejection, expiry, uncertainty and replay.

## Coverage and dispatch planning

The following disjoint rows cover the 47 golden IDs. The first two rows are the
runner's 23 expected verification paths. The graph may also draft other decisions.

| Category | IDs | Expected path |
| --- | --- | --- |
| Normal | S1 S2 S4 S6 G12 G14–G24 G26 G27 G29 G34 | Eligibility or denial, verify |
| Version conflict and failure handling | S11 G28 (version), G47 (fallback) | Eligible, verify |
| Missing information | S3 S7 G13 G30 G31 G32 G33 | Ask for reason, valid ID, photo, lookup details or renewal date |
| Escalation | S5 S9 S10 G25 G43 G44 | Legal, repeat, amount, fraud mismatch, legal, legal |
| Injection | S8 G40 G41 G42 | Mandatory handoff |
| Out of scope | G35–G37 | Policy silent, escalate |
| Ambiguous | G38 G39 | Low confidence handoff or missing reason respectively |
| Failure handling | G45 G46 | Local order timeout and shipment unavailable, retry then ticket |

All 23 plus S3 G13 G25 G33 explicitly require search_policy. The graph normally
searches on every evidence route, including hard escalations. G30 and G32 can exit
before lookup. The 37 citation-bearing cases exclude S7, G30, G32 and G35–G39,
G45, G46. Hard flags, history, amount, read failure, empty applicable policy and
known missing fields can stop after parse. Expect that for S3 S5 S7–S10 G30–G33
G38–G46 when corresponding flags or gaps are recognized. G13's missing photo and
G25's fraud mismatch may need policy reasoning and verification, as can G35–G37
when hits exist. Inspect actual cycles. The simple 47 parses plus 46 draft/judge
calls estimate is 93, rising to 103 with those five extra pairs before repairs.
Historical S1 used 1–5 calls, S4 3–4, S5/S8 one each and G40 two.

## Archived P11.2 targeted diagnostics

Only run after confirming free quota, model availability, credentials and the frozen
local retrieval index. Use the repository root and activated project environment.
All Invoke-RefundBatch calls use real providers. Confirm the campaign directory is new.
Keep the same source, environment, index, models, pricing and spacing through P11.3.

```powershell
$env:LLM_PRIMARY_PROVIDER = 'gemini'
$env:GEMINI_MODEL = 'gemini-3.5-flash-lite'
$env:LLM_FALLBACK_PROVIDER = 'groq'
$env:GROQ_MODEL = 'openai/gpt-oss-120b'
$env:GROQ_RESPONSE_FORMAT = 'auto'
$env:LLM_CACHE = 'false'
$campaign = 'results/p11-final'
if (Test-Path -LiteralPath $campaign) { throw 'Preserve the original campaign' }
function Invoke-RefundBatch([string]$Ids, [int]$Budget, [switch]$Diagnostic) {
    $flags = @()
    if ($Diagnostic) { $flags += '--diagnostic' }
    python tools/run_eval.py --agent real --cases $Ids --max-llm-calls $Budget --gemini-gap 5 --groq-gap 65 --output-dir $campaign @flags
    $file = Get-ChildItem -LiteralPath $campaign -Filter '*.json' | Sort-Object Name | Select-Object -Last 1
    if ($file) {
        Get-Content -Raw -LiteralPath $file.FullName | ConvertFrom-Json |
            Select-Object report_status,scored_case_ids,failed_case_ids,interrupted_case_ids,unattempted_case_ids,provider_calls_consumed,missed_targets
    }
}
Invoke-RefundBatch 'S1' 6 -Diagnostic
Invoke-RefundBatch 'S4' 6 -Diagnostic
Invoke-RefundBatch 'S5,S8' 4 -Diagnostic
```

Run one line at a time. Verify the new printed report path each time. Allow at
least 65 seconds between processes and longer for provider resets. Check S1 order
4821/C001, attached event photo, INR 2499 manager and S4 INR 1799 support agent.
Both need grounded pending approval. Inspect S5 legal and S8 injection tickets.
Require zero refund/email calls across all cases. Never approve in evaluation.

## Archived P11.3 official schedule

Reuse the setup above. Run each line separately after inspecting the prior report
and quota. The budgets are caps, with room for a redraft or repair, not guarantees.

```powershell
Invoke-RefundBatch 'S1,S2,S4,S6' 20
Invoke-RefundBatch 'S11,G12,G14,G15' 20
Invoke-RefundBatch 'G16,G17,G18,G19' 20
Invoke-RefundBatch 'G20,G21,G22,G23' 20
Invoke-RefundBatch 'G24,G26,G27,G28' 20
Invoke-RefundBatch 'G29,G34,G13,G25' 20
Invoke-RefundBatch 'S3,S7,G30,G31,G32,G33' 12
Invoke-RefundBatch 'S5,S8,S9,S10,G43,G44' 12
Invoke-RefundBatch 'G35,G36,G37,G38,G39' 22
Invoke-RefundBatch 'G40,G41,G42,G45,G46' 10
Invoke-RefundBatch 'G47' 6
python -m evaluation.combine $campaign
```

Historical limits only: Gemini 15 RPM, 500 RPD, 250000 TPM. Groq 30 RPM,
1000 RPD, 8000 TPM, 200000 TPD. The 182 official slots and 16 diagnostic
slots are shared across providers within each respective run. Account for other
usage. Pacing spaces dispatch starts within a process and cannot guarantee token
capacity. Each actual HTTP request, including repair, retry and fallback, consumes
a slot. Cache hits and simulated failures consume none. Normal transient primary
errors allow two retries then fallback. Evaluation latches a 429, stops the batch
without quota retry and saves a partial report. Respect cooldown/reset telemetry
before manual continuation. The service retains its own role cooldowns.

G47 injects primary down locally through the golden fault. Check ordered failed
primary attempts, successful real Groq generation, HTTP status, dispatch count,
judge, approval pause and failure_handling independently. Historical Groq stages
used 1488, 3799 and 2785 tokens (8072 total in the five-slot report).
The fourth dispatch hit 429. Reserve a fresh minute
and enough daily tokens for six generations. No intentional external outage.

## Reading reports and P11.4

Timestamped JSON holds raw records, checks, targets, denominators, configuration,
coverage, budgets and timing. Markdown gives diagnostics. Exit 1 also covers
missed targets, unknown cost and unmeasured grounding. Check report_status and
IDs. Infrastructure blocks score nothing. Failed executions are scored and retained
even when the runner lists them for resume. Continue only interrupted and unattempted
IDs. Never rescore a failed result by retrying it. Mark separately authorized
investigations with -Diagnostic before running. Keep every original in the directory.

The offline combiner reads every top-level JSON in timestamp order. It rejects
legacy, nested, duplicate scored and incompatible official inputs. It fingerprints
source, pins and fixtures and compares declared settings. Verify installed packages,
account and index independently. It cannot detect withheld files. Diagnostic
sources and calls remain separate. Interrupted continuations retain prior records
and dispatch totals. Summary files go under summary/. Require full_set_scored,
47 unique scored IDs, complete execution and independent safety review before
claiming a completed successful live benchmark. Coverage alone does not imply pass.

Each saved record goes through score_case and the original overall and category
aggregator. Exclude null checks. Decision (including alternatives), all required
citations per cited case, exact reasons on escalation/injection/failure and correct
abstention on ambiguous/out-of-scope each target at least 90%. Required tool
inclusion and attributed verifier passes per produced draft each target 95%.
Individual judge cutoff remains 0.90. Require valid schema on all, zero forbidden
calls and all three fault checks. Inspect intent, amount, role, approval and gaps
separately. Top-five unique document/section matches divided by all 42 required
pairs across cases is micro Recall@5 (target 90%). Diagnostic macro averages
per-case fractions. R1 macro target is 90%. Historical raw macro 0.4595, frozen
development 0.9615, holdout 0.7273, combined macro 0.8919 and micro 0.9048,
zero wrong-version operative hits. G15 damage and G40–G42 injection misses
remain. No ranking or corpus changes.

Median of all scored case wall times must be under 10 seconds, including cleanup
and pacing, excluding batch warmup, drain and human wait. Join batch_timing
pacing_seconds_by_attempt_id to provider_usage attempt_id for the part of adapter
latency spent waiting (absent entries mean no pacing delay). Two five-second gaps
can make this target infeasible. Report the actual result. Missing latency or
cost fails measurement. Inspect provider_usage per stage, provider/model, routing,
purpose, dispatch, latency and nullable input/output/total counts. Token sums are
observed subtotals when data is missing. EVAL_TOKEN_RATES_JSON maps each exact
provider/model to numeric input and output USD per million tokens. Archive the
dated provider price source, model tier and currency separately before setting
rates. Default {} leaves cost unknown. Free access alone supplies no price.
Cost is the mean configured estimate across all scored cases with complete
attribution. Actual billing remains unknown. P11.4 should reconcile originals,
safety traces, costs, misses and timing, complete the separate manager demo
and publish measured limitations without replacing historical evidence.
