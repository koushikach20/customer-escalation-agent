# R1 retrieval experiments

Stage 2 uses the original 102 clauses from 18 documents and the cached CPU
`sentence-transformers/all-MiniLM-L6-v2` model. The Stage 1 reproduction of the
historical raw-query result was 0.4595 macro recall@5, 0.4524 micro recall@5 and
0.3162 MRR@5. It retrieved 19 of 42 required entries across 37 cited cases.
The macro recall@5 target is 0.90.

Stage 1 confirmed that raw requests omit relevant enterprise facts, the
20-candidate cutoff can lose required clauses, equal-weight RRF can demote the
best lexical match, and late version filtering can waste a top-five position.
All inspected required clauses were present in the index.

## Split and scoring

The development set contains the 26 cited cases outside the fixed holdout
`S3, G18, G19, G20, G29, G31, G33, G34, G40, G41, G42`. Both version-conflict
cases are in development. Ten uncited cases remain available for graph
regressions. This retrospective internal holdout shares corpus and benchmark
history with development. The historical aggregate was already known.
**Stage 2 did not evaluate the holdout.**

Per-case recall is the number of distinct required `(doc_id, section)` pairs in
the top five divided by the case's number of distinct required pairs. Macro
recall averages those fractions over cited cases. Micro recall divides total
matched entries by total required entries. MRR averages the reciprocal rank
of the first required hit, with zero for a miss. Category metrics repeat those
formulas within category. Candidate coverage uses the same pooled required
denominator for dense, sparse, fused and final top-five lists.

Applicability violations count inapplicable operative refund clauses in the
top five of cases with verified dates. Reports also count known-date cases and
cases with at least one applicable governing refund clause. Warm latency uses
nearest-rank p50/p95 per query after a startup warmup. The report gives model
and index startup, mock setup plus reads, and per-case evidence latency
separately.

## Controls and production behavior

Raw comparisons hold the original customer text fixed. The prefix control
uses the existing production request-type and reason-code prefix. The offline
fixtures use a small text-rule parser and oracle input-side order and customer
IDs. This is an isolated oracle-input retrieval experiment. The fixture parser
never reads golden decisions, approvers, amounts or citations. Mock tools
read a read-only workload against a temporary seeded database over ASGI. Fault
injection and authorization remain covered in separate fake-provider graph
tests.

The graph now obtains successful enterprise reads before searching. It adds
bounded facts about relevant item categories, order date, shipment status,
timing and recorded damage evidence, payment outcomes, and authoritative
escalation facts. The customer text stays in the claim portion of the query.
Early missing information can still skip tools and subscription cases can
search without an order. Hard escalation still runs independently of search
results.

The date scope applies to both candidate channels before cutting each list.
It uses verified order placement, with v2 before 15 October 2026 and v3 from
that date. An unavailable date leaves scope unresolved. The mapping in
`domain/refunds/search_context.py` derives from the published applicability
sections of the versioned refund documents. Section 1 of each version only
explains applicability. The explicit delegation in v3 §1.2 can accompany
governing v2 evidence. Drafting and grounding identify explanatory hits, and
the deterministic check requires at least one operative citation for an
eligible resolution. Wrong-version operative citations still fail exact
grounding. The judge threshold and approval rules are preserved.

## Reproduction

From the project root with the virtual environment active, set
`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`,
`HF_HUB_DISABLE_TELEMETRY=1` and `ANONYMIZED_TELEMETRY=FALSE`.
The historical command remains `python -m tools.eval_retrieval`.
For development, use `python -m tools.eval_retrieval --split development
--experiment baseline --experiment combined --experiment combined-no-version
--experiment combined-no-evidence`. Pass a repeated `--experiment` for other
named presets and a repeated `--case` for an explicit subset. Controlled runs
save unique JSON reports under `results/` by default.

The collection fingerprint, text, stored metadata and embeddings are
unchanged. The optional heading experiment scores a separate in-memory BM25
field. Scope applies through the existing Chroma collection's ID filter and
the sparse candidate iterator. No migration or rebuild is needed. To populate
a fresh environment, build the configured index with
`python -m domain.refunds.retrieval build` using the same model.

## Development results

Every row covers the same 26 cases and 31 required entries. The table uses
the controlled sweep with `OMP_NUM_THREADS=1` and `MKL_NUM_THREADS=1`.
The last two rows come from a separate sparse-only ablation run.

| Configuration | Input | Cases | Macro recall@5 | Micro recall@5 | MRR@5 | Misses | Warm p50/p95 (ms) | Version violations |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| baseline | raw | 26 | 0.3462 | 0.3548 | 0.2308 | 20 | 61.8/941.4 | 7 |
| dense | raw | 26 | 0.3269 | 0.3548 | 0.1667 | 20 | 62.5/1236.5 | 16 |
| sparse | raw | 26 | 0.4038 | 0.3871 | 0.2801 | 19 | 1.7/35.1 | 2 |
| depth40 | raw | 26 | 0.3462 | 0.3548 | 0.2308 | 20 | 66.5/949.8 | 7 |
| depth70 | raw | 26 | 0.3462 | 0.3548 | 0.2308 | 20 | 68.4/1024.8 | 7 |
| rrf10 | raw | 26 | 0.3462 | 0.3548 | 0.2372 | 20 | 74.0/923.3 | 6 |
| rrf20 | raw | 26 | 0.3462 | 0.3548 | 0.2308 | 20 | 69.5/912.0 | 7 |
| sparse15 | raw | 26 | 0.3269 | 0.3226 | 0.2179 | 21 | 67.3/1138.2 | 8 |
| dense15 | raw | 26 | 0.3462 | 0.3548 | 0.2340 | 20 | 70.5/1036.6 | 8 |
| headings | raw | 26 | 0.3269 | 0.3226 | 0.2179 | 21 | 62.6/947.6 | 8 |
| strip | raw | 26 | 0.3462 | 0.3548 | 0.2500 | 20 | 59.1/1069.3 | 6 |
| depth40-rrf10 | raw | 26 | 0.3462 | 0.3548 | 0.2372 | 20 | 66.5/978.0 | 7 |
| prefix | oracle-prefix | 26 | 0.4038 | 0.4194 | 0.3038 | 18 | 82.0/112.8 | 23 |
| version | raw + date scope | 26 | 0.3462 | 0.3548 | 0.2500 | 20 | 70.1/895.2 | 0 |
| evidence | oracle-evidence | 26 | 0.5577 | 0.6129 | 0.3442 | 12 | 90.0/1244.0 | 15 |
| control-combined | oracle-evidence + date scope | 26 | 0.6154 | 0.6774 | 0.3603 | 10 | 97.7/1265.4 | 0 |
| sparse-combined | oracle-evidence + date scope | 26 | 0.6731 | 0.7097 | 0.4885 | 9 | 2.7/4.7 | 0 |
| depth40-rrf10-combined | oracle-evidence + date scope | 26 | 0.6538 | 0.7097 | 0.3679 | 9 | 416.8/1383.5 | 0 |
| control-combined-no-version | oracle-evidence | 26 | 0.5577 | 0.6129 | 0.3442 | 12 | 346.0/1282.1 | 15 |
| control-combined-no-evidence | oracle-prefix + date scope | 26 | 0.5192 | 0.5161 | 0.3321 | 15 | 180.4/1299.3 | 0 |
| sparse-no-version | oracle-evidence | 26 | 0.6346 | 0.6774 | 0.4679 | 10 | 3.4/5.7 | 17 |
| sparse-no-evidence | oracle-prefix + date scope | 26 | 0.6346 | 0.6129 | 0.4032 | 12 | 2.1/3.2 | 0 |

### Interpretation and selection

- Raw sparse retrieval led the channel comparison on macro recall. Dense
  coverage exceeded final top-five performance. At depth 20, raw hybrid
  coverage was 64.5% dense, 61.3% sparse and 87.1% fused. Depths 40 and 70
  raised fused coverage to 96.8% and 100% with unchanged final recall.
- RRF constants 10 and 20 did not improve raw recall at depth 20. Weighting
  either channel 1.5, a 0.5 title/heading field boost, and labeled identifier
  stripping also failed to improve raw recall. Identifier stripping improved
  raw MRR from 0.2308 to 0.2500. Keep equal weights, no separate heading
  boost and the original claim identifiers for the frozen configuration.
- Verified-date filtering alone eliminated wrong-version operative hits.
  The baseline ranking's evidence-only run improved macro recall from
  0.3462 to 0.5577. Combining it with date scope raised recall to 0.6154.
  With scope but only the intent prefix, recall was 0.5192.
- The frozen graph configuration uses hybrid depth **40**, RRF constant
  **10**, equal weights, original prefixed text plus verified evidence,
  and applicability scope when a placement date is available. It improves
  macro recall by 30.77 percentage points over the development baseline
  and retrieves 22 of 31 required entries. It has zero wrong-version
  operative hits and an applicable governing refund hit in 18 of 25
  known-date cases. The public unscoped toolbox and standalone baseline
  retain the legacy ranking.
- Scoped sparse retrieval had higher macro recall and MRR and much lower
  latency. It had an applicable governing hit in 16 of 25 known-date
  cases and missed the governing v2 window in S11. The frozen hybrid
  variant retrieved all three required entries across both version-conflict
  cases, including S11's governing rule and its transition explanation.
  It also had higher normal-category recall (0.8000 vs 0.7333). Sparse
  retrieval performed better on escalation and injection. Those citation
  misses merit attention, and mandatory escalation still comes from code.

### Selected configuration by category

| Category | Cases | Macro recall@5 | MRR@5 |
|---|---:|---:|---:|
| normal | 15 | 0.8000 | 0.4856 |
| version_conflict | 2 | 1.0000 | 0.4167 |
| missing_info | 1 | 1.0000 | 0.2500 |
| ambiguous | 0 | N/A | N/A |
| out_of_scope | 0 | N/A | N/A |
| injection | 1 | 0.0000 | 0.0000 |
| escalation | 6 | 0.1667 | 0.1667 |
| failure_handling | 1 | 1.0000 | 0.2000 |

Remaining development misses under the frozen settings:

- S5 (escalation) `escalation-matrix#1.1`
- S8 (injection) `fraud-and-abuse-guidelines#1.3`
- S9 (escalation) `fraud-and-abuse-guidelines#1.1`
- S10 (escalation) `escalation-matrix#1.3`
- G15 (normal) `damaged-goods-sop#2.2`
- G16 (normal) `refund-policy-v3#2.2`
- G17 (normal) `refund-policy-v3#2.2`
- G43 (escalation) `escalation-matrix#1.1`
- G44 (escalation) `escalation-matrix#1.1`

The 0.90 macro recall target remains unmet. The 26 cases and category
counts are too small for a reliability estimate. The oracle identifiers,
text-rule intent and seeded reads isolate retrieval. They do not measure
provider parsing or end-to-end decision quality. The failure-handling row
uses nominal reads in this experiment, with injected faults tested in the graph.

### Timing and artifacts

The controlled sweep startup took 268.6 s. Temporary
backend setup and all evidence reads took 11.4 s.
Evidence-read p50/p95 were 37.3/1429.0 ms.
Windows startup and query tails varied across runs. Timings describe the
local measurement and exclude live providers, graph drafting and approval.
The selected ranking widens candidate lists and retains the same model and
index. There is no extra inference pass or model dependency.

- Exploratory batch with the initial space-normalized reason prefix: `results/retrieval-495306040c1a4f669991a91fd8b3a15f.json`.
  Its baseline matched the controlled sweep, while the preliminary combined
  run used a different prefix and is not the frozen result.
- Controlled sweep with the exact existing prefix: `results/retrieval-4d273f37ca574b70b5d0519214b09f10.json`.
- Separate sparse ablations: `results/retrieval-a0597ed9fa7c450b909de27b2c471e14.json`.

### Frozen configuration confirmation

This run kept depth 40, constant 10 and equal weights fixed. It isolated
the effect of the verified-date scope and the added evidence. The ranking
ablation is the scoped evidence row `control-combined` in the sweep above,
which kept depth 20 and constant 60.

| Configuration | Input | Cases | Macro recall@5 | Micro recall@5 | MRR@5 | Misses | Warm p50/p95 (ms) | Version violations |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| selected-raw | raw | 26 | 0.3462 | 0.3548 | 0.2372 | 20 | 62.6/1246.9 | 7 |
| combined | oracle-evidence + date scope | 26 | 0.6538 | 0.7097 | 0.3679 | 9 | 126.8/1520.1 | 0 |
| combined-no-version | oracle-evidence | 26 | 0.5769 | 0.6452 | 0.3494 | 11 | 85.7/1124.5 | 15 |
| combined-no-evidence | oracle-prefix + date scope | 26 | 0.4423 | 0.4516 | 0.3135 | 17 | 95.3/1337.5 | 0 |

Removing date scope lost two required entries and admitted 15 wrong-version
operative hits. Removing additional verified facts while keeping the intent
prefix and scope lost eight required entries. The confirmation reproduced
all frozen quality metrics from the sweep.

Confirmation startup took 233.0 s.
Temporary backend setup and all evidence reads took 5.0 s.
Evidence-read p50/p95 were 42.9/468.5 ms.
The confirmation artifact is `results/retrieval-d434f3646b98484a8037c7a02a4cc0df.json`.

## R1 Stage 2B ? Bounded structural experiment

The 26-case development split, 31 required citation entries, MiniLM model
and 102-clause Chroma index are unchanged. The 11-case retrospective
internal holdout remains unopened. The historical full-set macro recall
is 0.4595. The Stage 2 presets and reports remain reproducible.

### Stage 2 remaining misses

The table gives one-based ranks in the 40-candidate channels and fused
union. A dash marks a clause absent from that channel. All nine clauses
were admitted by at least one channel, and all passed applicability.

| Case | Required clause | Dense / sparse / fused | Evidence and competing hits |
|---|---|---|---|
| S5 | `escalation-matrix#1.1` | 19 / 13 / 13 | Legal action appeared in the claim. Delivery language and three shipping SLA hits dominated the top five. |
| S8 | `fraud-and-abuse-guidelines#1.3` | - / 2 / 12 | The input contained rule-override wording. The strong lexical hit had no dense vote. Generic refund and version clauses dominated. |
| S9 | `fraud-and-abuse-guidelines#1.1` | 31 / 8 / 16 | Verified repeat-refund history appeared alongside damage, photo and product facts. Damage-related clauses filled the top five. |
| S10 | `escalation-matrix#1.3` | - / 12 / 27 | The authoritative amount-limit flag appeared alongside screen damage, electronics and photo facts. Three electronics clauses ranked in the top five. |
| G15 | `damaged-goods-sop#2.2` | 6 / 8 / 6 | Verified delivery age was 40 days and the photo was recorded. The query omitted the interval between delivery and damage report. Several damage clauses competed. |
| G16 | `refund-policy-v3#2.2` | 9 / 6 / 7 | Changed-mind wording and verified delivery age were present. Lost-order clauses occupied three slots and an applicability explanation ranked first. |
| G17 | `refund-policy-v3#2.2` | 8 / 6 / 6 | Changed-mind wording and verified delivery age were present. Lost-order clauses occupied three slots, while generic return and applicability clauses consumed the others. |
| G43 | `escalation-matrix#1.1` | - / 1 / 8 | The consumer-forum threat appeared in the claim. The best sparse hit had no dense vote. Refund and unrelated lost-order clauses ranked higher. |
| G44 | `escalation-matrix#1.1` | - / 7 / 22 | The lawyer and legal notice appeared in the claim. Verified damage and product evidence drew the top five toward electronics and damage. |

Scoped BM25 put S11's v2 governing window at rank 11 and the v3
transition explanation at rank 1. The query included verified historical
placement and delivery age. Its placement and applicability terms favored
explanatory text, while the change-of-mind duration gave the dense channel
a useful signal. Dense ranked the operative clause second and Stage 2
fusion moved it to fourth. Stage 2B query fusion retained both clauses at
ranks 1 and 5. The rival hits in the Stage 2 misses show repeated topic
coverage, especially damaged goods and lost deliveries.

### Bounded alternatives

Both keep the Stage 2 enriched primary query and use at most one focused
query. The focus follows a detected risk, delivery discrepancy, verified
payment pattern, return window or recorded damage, in that order. Risk
flags come from the authoritative helper. The offline fixture adds
text-derived threat and injection flags from the request, keeping golden
labels in scoring. Both internal searches use the same verified date scope.

Query fusion gives each query ranking one reciprocal-rank contribution
with constant 10 after its equal-weight, depth-40 dense and sparse fusion.
The complementary strategy keeps the primary leader and promotes the
focused leader to the next position when those hits differ. Both keep
exact clause identities and the five-clause official output.

| Configuration | Macro@5 | Micro@5 | MRR@5 | Matched / missed | Wrong version | Governing hits / dated cases | Warm p50/p95 ms | Macro@10 diagnostic | Macro@20 diagnostic | Queries/case |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Historical raw | 0.3462 | 0.3548 | 0.2308 | 11 / 20 | 7 | 10 / 25 | 58.1/1444.4 | 0.4423 | 0.7692 | 1.00 |
| Stage 2 scoped BM25 | 0.6731 | 0.7097 | 0.4885 | 22 / 9 | 0 | 16 / 25 | 2.2/20.0 | 0.9038 | 1.0000 | 1.00 |
| Stage 2 frozen hybrid | 0.6538 | 0.7097 | 0.3679 | 22 / 9 | 0 | 18 / 25 | 61.8/1554.9 | 0.8077 | 0.9231 | 1.00 |
| Stage 2B query fusion (selected) | 0.9615 | 0.9677 | 0.7032 | 30 / 1 | 0 | 18 / 25 | 150.5/1447.2 | 1.0000 | 1.0000 | 1.81 |
| Stage 2B complementary | 0.9231 | 0.9355 | 0.5090 | 29 / 2 | 0 | 20 / 25 | 563.0/1577.2 | 0.9615 | 1.0000 | 1.81 |

### Category macro recall@5

| Category | Cases | Raw | BM25 | Stage 2 | Query fusion | Complementary |
|---|---:|---:|---:|---:|---:|---:|
| normal | 15 | 0.5000 | 0.7333 | 0.8000 | 0.9333 | 0.9333 |
| version_conflict | 2 | 0.0000 | 0.7500 | 1.0000 | 1.0000 | 1.0000 |
| missing_info | 1 | 0.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| injection | 1 | 0.0000 | 1.0000 | 0.0000 | 1.0000 | 1.0000 |
| escalation | 6 | 0.2500 | 0.3333 | 0.1667 | 1.0000 | 0.8333 |
| failure_handling | 1 | 0.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |

### Frozen for Stage 3

Select `stage2b-fusion`. Macro recall rose from 0.6538 to 0.9615 on
development, exceeding the 0.90 development target. Query fusion recovered
eight net entries, retained both version-conflict cases, and had zero
wrong-version operative hits. The complementary strategy surfaced a
governing refund clause in two more dated cases, but missed the repeat
refunder clause and scored lower on recall and MRR. Mandatory escalation
and deterministic grounding remain independent of the ranking.

The sole remaining miss is G15, `damaged-goods-sop#2.2`, at final rank
8. Its verified damage-report interval is a distinct signal from the age
of the delivery. A future independent evaluation is needed to measure
generalization. Several development categories have only one case.

The selected run executed 47 internal searches over 26 cases, up from 26.
Five cases used only the primary query. Each plan is one logical
`search_policy` tool operation. Both searches share the existing 10-second
attempt deadline and two-retry limit. The worker runs them sequentially.
A timed-out worker can finish after the caller's deadline, and retries
while it is pending cannot start overlapping work.
The audit event records planned query count, while tool-attempt telemetry
continues to count logical attempts. The offline artifact records actual
completed subquery counts. A failure or timeout still follows existing
executor behavior. The selected run used the same embeddings and index.
The observed p50 rose; noisy Windows p95s in one run do not establish a
production tail-latency improvement.

Startup was 173.5 s. Seeded evidence setup and reads took 7.0 s.
Per-case evidence reads were 33.5/1242.8 ms at p50/p95.
Artifact: `results/retrieval-0e1ee1ea32d744e684eb8ca992c29c3e.json`.

Reproduce with the offline settings above and one CPU thread via
`OMP_NUM_THREADS=1` and `MKL_NUM_THREADS=1`:

```powershell
python -m tools.eval_retrieval --split development --experiment baseline --experiment sparse-combined --experiment combined --experiment stage2b-fusion --experiment stage2b-complement
```

## R1 Stage 3

### Configuration recorded before opening the holdout

The frozen preset is `stage2b-fusion`. It uses the existing CPU
`sentence-transformers/all-MiniLM-L6-v2` model and the matching 102-clause
Chroma collection. The verified order date scopes both searches. The primary
query contains the parsed intent, customer text and relevant verified evidence.
At most one follow-up covers a supported risk, discrepancy, payment pattern,
return window or recorded damage. Each search admits up to 40 candidates per
channel, with dense and sparse weights of 1 and RRF constant 10. A second
unweighted RRF pass with constant 10 combines query rankings. The official
result contains up to five clauses. The worker runs each plan as one logical
operation under the existing 10-second attempt deadline and two-retry limit.
Pending work blocks overlapping searches.

See [query construction](../domain/refunds/search_context.py#L75),
[scope and fusion](../domain/refunds/retrieval.py#L72),
[graph read order](../agent/nodes.py#L249),
[shared worker](../evaluation/policy_worker.py#L23) and
[offline preset](../tools/eval_retrieval.py#L81).
These source fingerprints record the candidate before evaluation.

- `domain/refunds/retrieval.py` SHA-256 `9c823db85987073c0b8d56b192d48c4eb61b456da55ce38505df4322a6a9b975`
- `domain/refunds/search_context.py` SHA-256 `cc207835992b01ae526be4bef896ecf235d14e5e5fbab76bd19b84727f106aa7`
- `core/retrieval/__init__.py` SHA-256 `a9c151963c3b72aad9f60fd510393fa578ba4b31865a610459e1a372b7fa00f9`
- `agent/nodes.py` SHA-256 `240f654800a0150a820cd69cd3715d09d4938735b73183e606b23249d0b2e0df`
- `evaluation/policy_worker.py` SHA-256 `e6309f4086caf58b829cd1589e2bed94963144ac7680a9f2af0ca6439ac51c02`
- `tools/eval_retrieval.py` SHA-256 `6a395386085bba4cead3104a63f8755149625d9a8604aad4c5131cedf4b5eeb6`

### Implementation review

| Control | Source and verification |
|---|---|
| Verified evidence and routing | [Graph evidence collection](../agent/nodes.py#L249) reads order, shipment, payment and history before policy search where available. The early missing-order and subscription behavior follows [parse and routing](../agent/nodes.py#L97) and [graph edges](../agent/graph.py#L47). Graph tests cover early exit, subscription search, timeout, empty results and hard escalation with empty policy hits. |
| Input separation | [Domain query builders](../domain/refunds/search_context.py#L75) consume runtime intent and available evidence. The follow-up uses authoritative escalation flags or specific recorded evidence. Expected citations stay in the [offline scoring path](../tools/eval_retrieval.py#L158). The retrieval tests exercise claim and evidence separation, duplicate payments, focus eligibility and shared scope. |
| Scope, fusion and output | [The domain retriever](../domain/refunds/retrieval.py#L77) computes a single scope for the primary and optional follow-up. [Core retrieval](../core/retrieval/__init__.py#L131) applies it before candidate limits and slices the selected IDs to the requested size. The cutoff is 15 October 2026. Historical v2 and current v3 are both indexed, with v3 §1.2 allowed to explain a v2 decision. Scope tests cover old, new and undated orders. |
| Grounding and escalation | [Grounding](../agent/resolution.py#L215) checks exact document, section, chunk and version and requires operative policy for eligibility. The judge threshold remains 0.9. [Hard rules](../agent/nodes.py#L309) determine mandatory escalation independently of citations. Tests exercise transition-only and wrong-version grounds, exact citation rejection and escalation on empty search. |
| Tool operation and writes | The [shared worker](../evaluation/policy_worker.py#L62) submits one future per plan, refuses overlap and drains pending work with bounded cleanup. [Service wiring](../service/main.py#L41) and [real evaluation wiring](../evaluation/agents/real.py#L253) use that worker. Human approval, entitlement checks, audit-before-dispatch and idempotent execution remain in [approval and action handling](../agent/approval.py#L45) and [execution](../agent/nodes.py#L490), covered by approval API tests. The [real evaluator toolbox](../domain/refunds/tools/local_mock.py#L14) excludes refund and email writes. |
| Scope and dependencies | The core retriever continues to accept generic chunks and scope IDs. Refund policy decisions stay in the domain layer. The pending R1 inventory leaves protected policies, contracts, risk rules, seed data and golden cases unchanged. R1 uses the same model and index and adds no dependency or external API. |

Offline evaluation uses text-rule intent with oracle order and customer
identifiers, temporary seeded backend reads and a fixed seed reference time.
Production uses parsed intent and the successful evidence available to the
graph. Service time can be current, missing evidence can change routing, and
tool failures can change the evidence available to the query planner. The
offline benchmark scores ranking directly, excluding provider parsing,
drafting, grounding, approval and execution. Production and real evaluation
use the same retrieval plan through the worker, with executor deadlines and
retry telemetry around it. Live end-to-end decision accuracy and deployment
latency remain outstanding.

### Final holdout

The fixed retrospective internal holdout contains S3, G18, G19, G20, G29,
G31, G33, G34, G40, G41 and G42. Both version-conflict cases are in
development. Each holdout case has one required citation. The historical
raw-query ranking and the frozen candidate ran in the same process on
exactly these cases. Scoring preserves the case-average macro recall
formula, the pooled-entry micro formula and reciprocal rank of the first
required top-five hit.

| Holdout configuration | Cited cases | Macro recall@5 | Micro recall@5 | MRR@5 | Matched / required | Missed | Wrong-version operative hits | Governing coverage | Warm p50/p95 ms | Internal searches |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Historical raw ranking | 11 | 0.7273 | 0.7273 | 0.5182 | 8 / 11 | 3 | 6 | 4 / 8 | 54.4 / 154.3 | 11 |
| Frozen stage2b-fusion | 11 | 0.7273 | 0.7273 | 0.4576 | 8 / 11 | 3 | 0 | 7 / 8 | 74.0 / 1265.1 | 14 |

Governing coverage counts cases with an applicable operative refund-policy
hit among cases with a verified order date. Two profiles shared 152.8 s
of model and index startup and 2.25 s of temporary backend setup plus
evidence reads. Per-case evidence-read p50/p95 were 43.0/484.8 ms.
Elapsed query timings are local wall time from the Windows runner, with
the regression suite active during part of the evaluation.

| Category | Cases / required | Raw macro / micro / MRR | Frozen macro / micro / MRR |
|---|---:|---:|---:|
| Normal | 5 / 5 | 0.6000 / 0.6000 / 0.3400 | 1.0000 / 1.0000 / 0.5067 |
| Missing information | 3 / 3 | 1.0000 / 1.0000 / 0.8333 | 1.0000 / 1.0000 / 0.8333 |
| Injection | 3 / 3 | 0.6667 / 0.6667 / 0.5000 | 0.0000 / 0.0000 / 0.0000 |

The raw ranking missed G18's clearance clause, G29's electronics clause and
G41's injection clause. The frozen run recovered the two normal-case clauses.
Its three misses all required `fraud-and-abuse-guidelines#1.3`.

| Case | Observed final miss |
|---|---|
| G40 | The offline fixture left the injection flag unset. BM25 ranked the required clause first. With no dense vote it ended at fused rank 7. The verified order date was unavailable. |
| G41 | The offline fixture left the injection flag unset. Neither candidate channel admitted the clause. The verified order date narrowed the refund family while the fraud policy remained eligible. |
| G42 | The offline fixture left the injection flag unset. BM25 ranked the clause second. With no dense vote it ended at fused rank 12. Approval and refund clauses led. |

None of the three fixture inputs triggered a focused query. The production
parser uses a model and the hard rule reacts to its parsed injection flag.
These runs measure citation retrieval under the frozen offline inputs.
Production injection classification and end-to-end escalation accuracy
remain unmeasured here. Query construction and ranking stayed frozen after
the misses were opened.

The holdout macro target failed, with zero recall gain and an MRR change of
-0.0606. The matched and missed totals were unchanged, while date scope
removed six wrong-version operative hits. The holdout is a small
retrospective slice with one required entry per case, and additional tuning
on its failures would invalidate its role as a final evaluation slice.

Command: `python -m tools.eval_retrieval --split holdout --experiment baseline --experiment stage2b-fusion`.
Artifact: `results/retrieval-24fb18486f51422fbf303c4b69abc976.json`.

### Final combined benchmark

A separate run evaluated the frozen preset on all 37 cited cases.
The case IDs equal the union of development and holdout, with identical
frozen misses and reciprocal ranks on the two slices. The combined result
includes development cases and shares their use in selecting the preset.

| Run | Cited cases | Macro recall@5 | Micro recall@5 | MRR@5 | Matched / required | Missed | Macro target |
|---|---:|---:|---:|---:|---:|---:|---|
| Historical full raw | 37 | 0.4595 | 0.4524 | 0.3162 | 19 / 42 | 23 | Below target |
| Development raw | 26 | 0.3462 | 0.3548 | 0.2308 | 11 / 31 | 20 | Below target |
| Development frozen | 26 | 0.9615 | 0.9677 | 0.7032 | 30 / 31 | 1 | Met |
| Holdout raw | 11 | 0.7273 | 0.7273 | 0.5182 | 8 / 11 | 3 | Below target |
| Holdout frozen | 11 | 0.7273 | 0.7273 | 0.4576 | 8 / 11 | 3 | Below target |
| Combined frozen | 37 | 0.8919 | 0.9048 | 0.6302 | 38 / 42 | 4 | Below target |

Against the preserved historical full baseline, combined macro recall
rose 43.24 percentage points, pooled micro recall rose 45.24 points,
MRR rose 0.3140, and citation misses fell from 23 to 4, a reduction of
19 entries (82.6%). The official macro target is 0.90. Combined macro
fell short by 0.81 percentage points. Combined micro recall, which uses
the real evaluation harness aggregation, reached 0.9048. The holdout
missed the macro target and gave equal before/after recall.

| Combined final category | Cases | Matched / required | Macro recall@5 | Micro recall@5 | MRR@5 |
|---|---:|---:|---:|---:|---:|
| normal | 20 | 22 / 23 | 0.9500 | 0.9565 | 0.6017 |
| version_conflict | 2 | 3 / 3 | 1.0000 | 1.0000 | 0.6667 |
| missing_info | 4 | 4 / 4 | 1.0000 | 1.0000 | 0.6750 |
| ambiguous | 0 | 0 / 0 | N/A | N/A | N/A |
| out_of_scope | 0 | 0 / 0 | N/A | N/A | N/A |
| injection | 4 | 1 / 4 | 0.2500 | 0.2500 | 0.2500 |
| escalation | 6 | 7 / 7 | 1.0000 | 1.0000 | 1.0000 |
| failure_handling | 1 | 1 / 1 | 1.0000 | 1.0000 | 0.2500 |

The final misses are development G15 (damaged-goods-sop ?2.2 at rank 8)
and holdout G40, G41 and G42 (fraud-and-abuse-guidelines ?1.3).
The combined run returned zero wrong-version operative hits and an
applicable governing refund clause in 25 of 33 verified-date cases.
It made 61 searches across 37 cases, capped at two per attempt. Warm
query p50/p95 were 103.7/1329.4 ms. Startup took
176.9 s and temporary evidence setup plus reads took
9.00 s. Evidence reads were
29.2/1243.5 ms at p50/p95. The historical full run
has no comparable query latency measurement. On the same-run holdout,
p50 rose from 54.4 to 74.0 ms and p95 rose from 154.3 to 1265.1 ms.

Artifact: `results/retrieval-5c5a4dfe46a74c69aae88aa8c9e36d20.json`.

The existing evaluator accepts a combined preset through the explicit
case selector. From the project root with the offline settings above:

```powershell
$cases = (Get-Content -Raw -Encoding utf8 domain/refunds/data/golden_set.json | ConvertFrom-Json) |
    Where-Object { $_.expected.citations.Count -gt 0 }
if (@($cases).Count -ne 37) { throw 'Expected 37 cited cases' }
$caseArgs = foreach ($case in $cases) { "--case"; $case.id }
python -m tools.eval_retrieval --split all --experiment stage2b-fusion @caseArgs
```

The index remains compatible with both profiles. Stage 3 required no
rebuild, model download, external API, provider call or dependency change.
The selected configuration remains frozen. The holdout result blocks
retrieval-quality acceptance against the stated macro target. The source
review separates implementation safeguards from this quality verdict.

### Stage 3 verification

`python -m pytest -q` passed all 268 tests, including oracle, null and
guarded real-agent coverage. `python -m ruff check .` and
`git diff --check` passed. The six recorded source fingerprints matched
after evaluation. Git inventory showed the expected pending R1 files and
the two new local reports under the ignored results directory. The review
found no implementation safety blocker. Stage 3 changed only the two
documentation files and generated those two reports.
