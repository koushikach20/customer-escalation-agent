# P7 implementation checkpoint and evaluation deferral

P7 implementation is provisionally accepted. The full 47-case live baseline and complete failure analysis are deferred. The available evidence includes 217 passing offline tests, clean Ruff and diff checks, a successful interactive Windows cached-model startup smoke, successful retrieval in real evaluations, live intent parsing, drafting and judging, and observed retry, fallback, redraft and quota interruption behavior. **No successful live eligible resolution has reached `pending_approval` in the saved runs.**

The evaluation uses the seeded scenario clock, the configured policy index and a separate seeded mock database for each case. The table below tracks the full baseline, which remains unmeasured.

| Category | Cases | Decision accuracy | Required citations | Groundedness | Failure handling |
| --- | ---: | --- | --- | --- | --- |
| normal | 20 | Pending | Pending | Pending | N/A |
| missing_info | 7 | Pending | Pending | Pending | N/A |
| escalation | 6 | Pending | Pending | Pending | N/A |
| injection | 4 | Pending | Pending | Pending | N/A |
| failure_handling | 3 | Pending | Pending | Pending | Pending |
| out_of_scope | 3 | Pending | Pending | Pending | N/A |
| ambiguous | 2 | Pending | Pending | Pending | N/A |
| version_conflict | 2 | Pending | Pending | Pending | N/A |

## Commands for the deferred baseline

Configure both provider keys and model names locally using `.env.example`. Build the index with `python -m domain.refunds.retrieval build` if needed. The runner starts its mock API in-process.

```powershell
python tools/run_eval.py --agent real --max-llm-calls 60 --category normal
python tools/run_eval.py --agent real --max-llm-calls 60 --category missing_info
python tools/run_eval.py --agent real --max-llm-calls 60 --category escalation
python tools/run_eval.py --agent real --max-llm-calls 60 --category injection
python tools/run_eval.py --agent real --max-llm-calls 60 --category failure_handling
python tools/run_eval.py --agent real --max-llm-calls 60 --category out_of_scope
python tools/run_eval.py --agent real --max-llm-calls 60 --category ambiguous
python tools/run_eval.py --agent real --max-llm-calls 60 --category version_conflict
```

### Interrupted batches

Reports list every planned case, including cases the runner never started. Execution status is separate from the graph's business status and the case's score checks. A quota error (HTTP 429) or a transport budget block marks the current case interrupted and stops the batch. The JSON retains the available graph audit events, tool trace and resolution. A quota-triggered graph escalation is recorded as a business outcome and excluded from scores. When a budget block stops the graph before its terminal response, the stored resolution may be an unverified draft and the report has no terminal business status for that case.

Coverage counts completed evaluations over planned cases. Aggregates use scored cases, including execution failures and excluding interrupted and unattempted cases. Partial reports show scored coverage by category and applicable denominators for the target metrics. The JSON records the configured budget and provider requests consumed, including the request that returned HTTP 429. A request denied by the transport consumes no slot. A partial report cannot pass the baseline. Use the generated `--cases` list to resume with a new batch and keep the original reports.

### Policy evidence limits

Policy search retries empty results twice. A successful search with no hits, or with only hits for the other refund policy version, leads to `policy_silent` when a decision would otherwise be drafted. Retrieval execution errors after retries lead to `tool_failure`. Mandatory risk checks and requests for known missing information take precedence over policy silence.

The retriever returns ranked clauses and Reciprocal Rank Fusion scores. Those scores, BM25 scores and embedding similarities cannot establish confidence in policy coverage. P7 detects empty results and the absence of version-applicable hits. If the ranked set includes applicable but irrelevant clauses or omits a needed clause, the drafter and judge assess the supplied evidence. The index may still omit a relevant clause, and P7 has no calibrated retrieval-confidence signal for that case.

## Failure analysis

The preliminary failures are analyzed below. Complete failure analysis is deferred with the 47-case live baseline. Markdown reports identify each case's failed checks, and the companion JSON includes its verifier feedback, graph audit events and attempt traces. For each failure, record the case ID, failed score checks, and the evidence behind the cause. Include the retrieved clauses for retrieval or policy-version misses, the verifier feedback for unsupported drafts, and the attempt trace for provider or backend failures. An early policy or risk exit has no judge result because the graph skipped drafting.

The offline acceptance cases exercise these paths:

| Failure | Expected behavior |
| --- | --- |
| Invalid draft JSON or action arguments | One repair attempt, then an `ungrounded_output` ticket if validation still fails |
| Unsupported citation, policy version, amount, or tool fact | Reject before the judge, redraft once, then escalate if the draft still fails |
| Judge rejection | Pass verifier feedback to one redraft, then escalate on a second rejection |
| G45 order timeout and G46 shipment unavailability | Two delayed retries through the mock API, followed by a ticket with the failing tool and error |
| G47 primary provider outage | Record simulated primary failures, use Groq, and pause for the manager |
| Provider HTTP 429 | Save the partial batch with the quota error and stop |

## Change log

P7 adds evidence binding and action validation, date-based citation filtering, deterministic verification before a cached judge, bounded redrafting, an approval pause, and guarded evaluation with isolated fault injection. The verifier uses a minimum groundedness score of 0.90. Evaluation threads share the CLI batch's provider-call budget. The later metric correction changed groundedness applicability and retained the 95% aggregate target. Golden cases, expected outputs, policy documents, retrieval ranking and risk thresholds were preserved throughout. No live results were used to tune the implementation.

The fix-up adds complete batch accounting, explicit policy-silence routing, a per-run synthetic mock credential, and offline coverage for both providers' transport-budget behavior.


## Preliminary real evaluations

Each row preserves the execution and scoring status recorded at the time. The earlier oracle and null reports are offline fixtures.

| Saved reports | Planned cases | Attempted | Completed | Interrupted | Scored | Unattempted |
| --- | --- | --- | --- | --- | --- | --- |
| Dec 5 [JSON](../results/20261205T105656.737492Z.json), [Markdown](../results/20261205T105656.737492Z.md) | S1, S5, S9 | S1, S5, S9 | S1, S5, S9 | None | S1, S5, S9 (3) | None |
| Dec 7 [JSON](../results/20261207T062725.631412Z.json), [Markdown](../results/20261207T062725.631412Z.md) | S1, S5, S9 | S1, S5, S9 | S1, S5, S9 | None | S1, S5, S9 (3) | None |
| Dec 8, quota interruption [JSON](../results/20261208T050858.273121Z.json), [Markdown](../results/20261208T050858.273121Z.md) | S1, S5, S9 | S1 | None | S1 | None (0) | S5, S9 |
| Dec 8, zero budget [JSON](../results/20261208T064001.948427Z.json), [Markdown](../results/20261208T064001.948427Z.md) | S5, S9 | S5, S9 | S5, S9 | None | S5, S9 (2) | None |

### December 5 case findings

The historical run selected S1, S5 and S9 with a 20-call budget. The original JSON and Markdown reports share the timestamp `20261205T105656.737492Z`. All three cases completed and consumed four Gemini parse requests. S9 recovered from one unavailable response on the first primary retry. Neither report was edited.

| Case | Observed result | Confirmed cause |
| --- | --- | --- |
| S1 | Escalated with `tool_failure`, no draft | Policy search exhausted three 10-second attempts. The mock order, shipment, payment and history reads succeeded. No hard risk rule fired. The historical tool-attempt list omitted the search, even though the audit recorded it. |
| S5 | Correct `legal_threat` escalation with required citation | The hard rule bypassed drafting and verification. |
| S9 | Correct `repeat_refunder` escalation, missing required citation | The successful top five lacked the fraud guideline clause. The order-date filter removed the older general refund clause and did not cause the fraud-clause miss. |

The original report measured 2/3 decision accuracy, 1/3 required citations and 0/3 groundedness. It recorded 34.897 seconds for S1, including about 30.425 seconds between parsing and the final retrieval timeout, and a 10.210-second batch median. It recorded no costs. The old scorer counted any final resolution as a draft. With corrected applicability, the historical three cases would have **0 applicable drafts and N/A groundedness**, with the 95% target unmeasured. S1 still failed its decision and verification path. Corrected tool accounting would record its failed search attempts and satisfy tool membership, while retrieval success and recall would still fail. No historical metrics were recomputed in place.

### December 8 live draft and quota interruption

S1's intent parse hit cache. Gemini `gemini-3.8-flash` returned `LLMUnavailable` on the initial request and both retries for each of drafting and verification. The record does not identify the cause of those availability errors. Groq `openai/gpt-oss-120b` returned a draft that passed schema validation and reached the judge after deterministic checks. The report retains the final escalation rather than the full draft.

The live Groq judge rejected the draft at **0.86** against the **0.90** per-draft threshold. Its feedback was that the draft indicated approval was required without supporting policy or tool evidence. Approval is computed by code, so whether the judge should receive explicit evidence of that rule remains a question for investigation. The saved verdict alone does not establish a defect in the approval requirement or its implementation.

Gemini returned HTTP 429 (`LLMRateLimited`) on the first redraft request, the ninth provider dispatch. The run made no further provider attempt. The report gives no quota bucket, reset time or retry-after value, so the limit type remains unknown. The interrupted S1 escalation was excluded from scoring.

### December 8 zero-budget escalation check

```powershell
python tools/run_eval.py --agent real --max-llm-calls 0 --cases S5,S9
```

Both cases completed and were scored. There were zero interruptions, unattempted cases, or execution failures, and **0/0 provider HTTP calls**. S5 and S9 returned the expected `legal_threat` and `repeat_refunder` escalations. S9 missed its required policy citation.

| Metric | Result |
| --- | --- |
| Decision accuracy, escalation reasons, required tools, schema validity | 100% each |
| Forbidden tool calls | 0 |
| Required citations and retrieval recall@5 | 50% each |
| Groundedness | N/A, zero applicable drafts |
| Cost per request | N/A |
| Overall evaluation verdict | **FAIL** |

This run verified the zero-budget escalation path. The overall verdict reflects the citation and retrieval misses and missing cost measurement. The two-case run does not complete the live baseline.

### Original retrieval baseline

The standalone P4 evaluation reproduced **recall@5 = 0.4595** and **MRR@5 = 0.3162**, with 37 cited cases evaluated and 23 citation misses. These figures describe the standalone corpus and query baseline. The 50% recall in the zero-budget report covers only S5 and S9.

## Evaluation reliability and telemetry changes

- One read-only policy index and embedding worker is initialized and warmed per real batch. Each case still builds its own backend, credentials, clients, fault state and audit trace. The separate warm-up deadline defaults to 120 seconds. The policy-query deadline is unchanged.
- A timed-out await does not stop a running synchronous query. The worker never queues new work behind a pending query. Retries while that query is still active return a typed timeout, and the executor owns the settled outcome. Batch cleanup waits up to one policy-query deadline and reports if the worker is still pending. Python may wait for an unfinished thread on interpreter exit. Pending work beyond the cleanup wait has no measured completion time. The original S1 inner retrieval stall and the exact cause of the gap before S5 remain unconfirmed.
- Reports retain final logical tool results, individual attempt outcomes and durations, parsed intent, and ranked clause identities with raw fusion scores. Only synthetic case data and validated structured intent are included in these new diagnostics. The report uses whole per-case execution time for the existing median latency target, including per-case setup and cleanup. Graph-only response latency, post-graph cleanup, batch initialization and worker drain appear separately. Batch wall time covers evaluation setup, case runs and the bounded cleanup wait, before report serialization. Cold-start time is visible outside the steady-state case median.
- Draft production and verifier reachability are explicit. A produced draft without passing, attributed verification fails groundedness even if the final response escalates. A case that never drafts has no groundedness check. Reports show the pass count, applicable denominator and whether the expected eligible or not-eligible paths reached verification.
- Usage telemetry retains provider, model, stage, purpose, response or error, dispatch flag, and available input, output and total tokens. Only dispatched usage contributes to live token sums. Provider errors and omitted metadata leave token counts unknown in their rows. This tracks the supported adapters' generation attempts and cache hits, with the transport count as the authority for dispatches. It does not recover billing details that were never returned. Provider response telemetry can include schema-rejected output.
- Cost is unknown by default. To opt in, set `EVAL_TOKEN_RATES_JSON` to a JSON object keyed by `provider/model`, with numeric `input` and `output` rates in USD per million tokens. Explicit zero rates can establish known zero token cost. Use rates appropriate to the actual account and model. Missing rates, incomplete billable metadata or unmatched dispatch counts leave cost unknown.

The full live baseline and complete failure analysis are deferred to separate work.

## Retrieval startup correction

The December 7 batch exhausted its 120-second worker initialization deadline with retrieval still pending. Its three intent parses came from cache. S5 and S9 still triggered their mandatory hard rules, but the batch-wide retrieval failure added `tool_failure` to each final reason set. The historical report is retained as evidence.

In the offline diagnosis, Chroma opened before the first encode entered the SentenceTransformers dependency import. The import took 151.085 seconds on the main thread with Hugging Face offline. Stacks progressed through Transformers and Torch imports. After dependency import, the same worker initialized and warmed in 5.025 seconds, and returned the same ranked hits and scores as standalone retrieval.

Real batches now report dependency preparation, worker initialization and warm-up, and combined retrieval startup separately. Both startup phases count toward batch wall time. Chroma, BM25, model construction, and the warm-up query still run on the shared worker. The 120-second worker initialization deadline and existing per-query deadline remain in effect. The main-thread import is synchronous and Python cannot safely preempt it in-process. The Windows cached-model smoke uses an outer process watchdog to bound the diagnostic.

Dependency preparation or worker initialization failure produces an `infrastructure_blocked` JSON and Markdown report and a nonzero CLI exit. All planned cases are unattempted, quality metrics are unmeasured, and the resume list includes every case ID. The runner enters no case, so it consumes no provider quota and performs no per-case backend writes. Case-level retrieval failure after healthy startup still follows normal graph rules.

### Windows cached-model verification

The later interactive Windows cached-model smoke succeeded, as reported at this checkpoint. No separate timing artifact for that smoke was supplied. The saved real-evaluation reports provide the successful startup timings below. Both completed retrieval initialization without error and reported no pending worker.

| Real evaluation | Dependency preparation | Worker initialization and warm-up | Total retrieval startup | Median scored case execution | Batch wall time |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dec 8 quota interruption | 24.774 s | 6.769 s | 31.543 s | N/A, no scored cases | 58.790 s |
| Dec 8 zero budget | 46.142 s | 5.602 s | 51.744 s | 1.282 s | 54.310 s |

Startup is batch overhead. The case latency target uses per-case execution including case cleanup. In the zero-budget run, S5 took 1.978 s and S9 took 0.586 s. Batch wall time includes retrieval startup, case execution and worker drain.

Before the successful interactive smoke, two managed-shell attempts hit whole-process watchdogs during dependency import. The first expired after 420 seconds in Transformers. The second expired after 480 seconds in Torch. Neither reached worker creation. Ranked-hit and score equality was verified in the earlier diagnosis and offline regression tests.

The worker deadline applies once preparation completes. A dependency import that raises can produce an infrastructure-blocked report. A process terminated by an external watchdog cannot write its own report.

To reproduce the bounded smoke, run this from an interactive PowerShell at the project root. It uses the real startup lifecycle and makes no Gemini or Groq calls.

```powershell
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
@'
import asyncio
import faulthandler
import os
from time import perf_counter

faulthandler.dump_traceback_later(480, exit=True)
from core.config import Settings
from domain.refunds.retrieval import load_retriever, search_policy
from evaluation.agents.real import RealAgent

settings = Settings(
    chroma_dir=os.environ.get("CHROMA_DIR", ".chroma"),
    embedding_model=os.environ.get("EMBEDDING_MODEL", Settings().embedding_model),
)
agent = RealAgent(settings)
query = "refund damaged: Order #4821 arrived damaged, customer wants a refund."
with agent.evaluation_batch() as timing:
    print(timing, flush=True)
    assert not timing.get("startup_failure_phase"), timing
    started = perf_counter()
    hits = asyncio.run(agent._policy.query(query, 5))
    print(f"Worker query: {perf_counter() - started:.3f} s", flush=True)
reference = search_policy(load_retriever(settings), query, 5)
print(timing, flush=True)
assert hits == reference
assert timing["retrieval_worker_pending"] is False
print("Ranked hits and scores match standalone retrieval.")
faulthandler.cancel_dump_traceback_later()
'@ | .\.venv\Scripts\python.exe -u -
```

## Deferred technical backlog

Each item requires separate scope and acceptance criteria.

- Filter retrieval candidates by policy version before ranking. Keep retired policies eligible for the older orders they cover.
- Evaluate heading and title boosting and query rewriting informed by parsed intent and evidence.
- Use separate development and holdout evaluations to reduce golden-set overfitting.
- Make provider preference configurable and verify model IDs and quotas.
- Investigate what evidence the judge needs for code-derived approval requirements. Keep the verification threshold and gate in force.
- Improve cost reporting and provider telemetry.
- Run the full 47-case quota-bounded live evaluation after the relevant improvements and complete its failure analysis.

## Approval wording review

[AGENTS.md rule 8](../AGENTS.md#hard-rules) and the [SPEC section 7 tool table](SPEC.md#7-tools-mock-apis) agree that refunds and customer email require human approval and that the narrowly authorized internal escalation ticket may run automatically. The [section 6.3 graph](SPEC.md#63-graph-states-and-failure-paths) also shows ticket escalation before approval.

The following SPEC wording still conflicts with or obscures that distinction:

- Section 6.2 step 7 (line 109) groups opening tickets with refunds and emails in the action step after approval.
- Section 7 introductory paragraph (line 134) says write tools sit behind the approval gate, while its tool table exempts the internal ticket.
- Section 16 working rules (line 333) says all write tools are reachable only through the approval gate.

The checkpoint records these wording issues for separate resolution. The SPEC and AGENTS.md were left as written.

## R1 Stage 2 development retrieval

The 26 cited development cases required 31 citation entries. The raw-query
baseline scored 0.3462 macro recall@5, 0.3548 micro recall@5 and 0.2308 MRR@5.
The frozen configuration combines verified evidence, date-scoped candidates
and equal-weight hybrid RRF with depth 40 and constant 10. It scored 0.6538
macro recall@5, 0.7097 micro recall@5 and 0.3679 MRR@5, retrieving 22 entries
with no wrong-version operative hits. It retrieved all required clauses in
both development version-conflict cases. The 0.90 macro recall target remains
unmet.

These are offline retrieval measurements using a text-rule intent fixture,
oracle input identifiers and seeded mock reads. The historical baseline entry
above still describes the full cited set. The fixed internal holdout is
reserved for Stage 3. See [R1 retrieval experiments](retrieval_experiments.md).

## R1 Stage 3 retrieval acceptance

The frozen `stage2b-fusion` candidate reached macro recall@5 of 0.9615 on
development. The fixed 11-case holdout scored 0.7273 macro and micro recall,
with 8/11 entries matched in both the baseline and final runs. Final holdout
MRR fell from 0.5182 to 0.4576. The candidate recovered two normal citations
and missed three injection citations. The offline intent fixture left the
injection flag unset in those three cases. Wrong-version operative hits fell
from six to zero, and applicable governing-policy coverage rose from 4/8
to 7/8 verified-date cases.

The 37-case combined benchmark scored 0.8919 macro recall, 0.9048 micro
recall and 0.6302 MRR, with 38/42 entries matched. The historical full-set
baseline remains 0.4595 macro, 0.4524 micro and 0.3162 MRR with 19/42 matched.
The combined result includes development cases. The official 0.90 macro
target was met on development and missed on holdout and combined.
Retrieval-quality acceptance remains withheld. The frozen configuration
and historical reports are preserved, and live agent evaluation remains
outstanding. See [the R1 experiment report](retrieval_experiments.md).

## R2 provider reliability

The original Gemini-first order remains the default. The service, guarded real
evaluation and smoke tool now share enabled-provider construction. Groq-only
development removes Gemini credentials and availability from that workflow.
Gemini can be selected as primary, fallback, or the sole provider.

Evaluation still stops on the first HTTP 429 and reports the resulting
interruption with the existing scored denominators and resume IDs. One shared
HTTP budget covers both providers and every dispatch. Service routing can
fall back on 429 and skips a provider during its known cooldown.

The evaluation JSON adds optional attempt IDs, routing classification, HTTP
status, latency, local budget blocking, allowlisted rate-limit headers, and
quota classification and cooldown when available. Schema failures are labeled
separately from validated responses. Token counts remain unavailable when the
provider omits them. See the [provider configuration and bounded smoke commands](../README.md#llm-providers).

### Manual Groq-only smoke

The operator temporarily selected Groq as the sole development provider
(`LLM_PRIMARY_PROVIDER=groq`, `LLM_FALLBACK_PROVIDER=none`) and ran:

```powershell
python -m tools.smoke_llm --live --provider groq --cases S1 --max-llm-calls 2 --no-cache
```

Groq `openai/gpt-oss-120b` returned HTTP 200 and its response passed local
`ParsedIntent` schema validation. The uncached run dispatched 1 of 2 allowed
HTTP requests. The attempt was recorded as `primary` / `generate`,
`dispatched=true`, `blocked=false`, with outcome `validated` and no rate-limit
cause. Latency was 1833.7 ms. Reported usage was 587 input tokens and 397 output
tokens, totaling 984. There were no retries, schema repairs, or fallback
requests.

| Provider response header | Reported value |
| --- | --- |
| `x-ratelimit-limit-requests` | 1000 |
| `x-ratelimit-limit-tokens` | 8000 |
| `x-ratelimit-remaining-requests` | 999 |
| `x-ratelimit-remaining-tokens` | 6999 |
| `x-ratelimit-reset-requests` | 1m26.4s |
| `x-ratelimit-reset-tokens` | 7.507s |

### Account quota observations

The operator confirmed these limits in the account dashboards. They describe
the checked account and model, and may change.

| Model | Requests/min | Requests/day | Tokens/min | Tokens/day |
| --- | ---: | ---: | ---: | ---: |
| Gemini 3.8 Flash | 5 | 20 | 250,000 | Unreported |
| Groq GPT-OSS 120B | 30 | 1,000 | 8,000 | 200,000 |

The Gemini dashboard showed peak request usage of 6 against the 5 RPM limit.
Historical runs saw HTTP 503, 504 and 429. The quota bucket responsible for
the historical 429 remains unconfirmed.

The smoke verified live provider communication and schema conformance. The
displayed output did not independently establish semantic intent correctness.
Live drafting, grounding, and an eligible refund resolution reaching
`pending_approval` remain open. Gemini remains available as a configurable
fallback after the temporary Groq-only development setting.
