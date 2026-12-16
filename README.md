# Customer Escalation & Refund Resolver

![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB) ![LangGraph 1.2.25](https://img.shields.io/badge/LangGraph-1.2.25-175A49) ![FastAPI 0.162.5](https://img.shields.io/badge/FastAPI-0.162.5-00796B) ![React 19](https://img.shields.io/badge/React-19-164E63) ![Docker Compose v2](https://img.shields.io/badge/Docker_Compose-v2-1D4ED8)

A production-oriented, policy-grounded agentic AI service for synthetic customer support. It turns a complaint into a cited recommendation, explains what evidence is missing and pauses for human authorization before issuing a mock refund or queueing a customer email.

**[Run locally](#quick-start) · [Docker guide](docs/deployment.md) · [Architecture](docs/architecture.md) · [API](docs/api.md) · [Evaluation evidence](docs/evidence/README.md)**

**Technical report (PDF)** — pending publication · **Demonstration video** — pending recording

## Original problem statement

> Build an agentic AI workflow that interprets a business request, reasons across multiple steps, retrieves enterprise knowledge, invokes external tools/APIs, and generates a structured response with human-in-the-loop approval, hallucination checks, evaluation metrics, failure handling, and deployment as a production-ready service.

This is the user-supplied Incedo requirements baseline. The [student-authored design specification](docs/SPEC.md) applies it to refunds and escalations. The complete employer-issued document and separate submission instructions were unavailable. Production readiness remains a goal with [documented gaps](#limitations-and-next-steps).

## From complaint to decision

“I was charged twice” can describe two settled payments or one failed attempt followed by a successful charge. A support agent needs the payment records, the applicable policy and an auditable decision before money moves. The resolver brings those checks into one review.

| Stage | What the reviewer can inspect |
|---|---|
| Interpret | Natural-language intent, confidence and missing details. Some gaps stop processing before an enterprise lookup. |
| Gather | Order, shipment, payment and refund-history reads as applicable. Hybrid policy search uses a verified order date when available to scope versions. |
| Decide | Deterministic risk and eligibility safeguards constrain the structured draft. Mandatory risks and unsupported topics can trigger an internal handoff. A narrow authorization permits an automatic escalation ticket only. |
| Verify | Policy citations and enterprise references accompany the recommendation. Deterministic checks and a grounding judge can reject a draft. Schema repair and redrafting have separate bounds. |
| Authorize | A simulated support agent or manager can approve, reject or edit an eligible proposal within the review window. Edits require reverification. Expiry triggers escalation. |
| Execute | The service records a durable decision, prepares keyed writes and checks receipts. The dependent email waits for confirmed refund success. An uncertain outcome requires reconciliation. |
| Inspect | Ordered audit events distinguish preparation from confirmation. Provider retries and fallback are bounded. Recorded investigations show failures that may not occur during a walkthrough. |

## System architecture

The React client uses a single origin. FastAPI runs the stateful graph, while the enterprise service owns the synthetic business records. Provider credentials stay on the server.

```mermaid
flowchart TB
  UI["React workspace in browser"] -->|Same origin /api| N["Nginx"]
  N -->|Serves SPA| UI
  subgraph svc["API container"]
    F["FastAPI and workflow service"] --> G["LangGraph"]
    G --> D["Refund domain rules and tools"]
    G --> C["Generic core infrastructure"]
    D --> C
    C --> H["Hybrid retrieval"]
    H --> V["MiniLM and Chroma"]
    H --> B["BM25 and reciprocal rank fusion"]
    C --> L["Gemini and Groq adapters"]
  end
  N -->|Strip /api| F
  F --> S[("SQLite checkpoints, requests and approvals")]
  F --> A[("SQLite audit")]
  D -->|Private REST| E["Mock enterprise service"]
  E --> M[("Enterprise SQLite and idempotency ledger")]
  L -->|External HTTPS| P["Enabled Gemini or Groq provider"]
```

## Agent workflow

This is the checkpointed service graph. The policy lookup is part of evidence gathering. A clarification or escalation can end a request without drafting or executing a refund.

```mermaid
flowchart TD
  S([START]) --> P[parse_intent]
  P -->|Early gap| I[needs_info]
  P -->|Parsed| G["gather_evidence · enterprise reads and policy search"]
  G --> R["hard_rule_check · risk and coverage"]
  R -->|Missing details| I
  R -->|Enough evidence| D["draft_resolution · bounded schema repair"]
  D --> V[verify_grounding]
  V -->|First rejection| D
  V -->|Passed| A[approval_gate]
  A -->|Pending| W["wait_for_approval · interrupt and resume"]
  W -->|Approved or verified edit| X[execute_actions]
  W -->|Rejected| Z([END])
  W -->|Expired or unsafe| E[escalate]
  A -->|No review required| Z
  X -->|Completed| Z
  P -->|Failure or limit| E
  G -->|Step limit| E
  R -->|Risk, failure or unsupported request| E
  D -->|Failure or limit| E
  V -->|Exhausted or unsafe| E
  A -->|Unsafe or limit| E
  X -->|Execution failure| E
  I --> Z
  E --> Z
```

See the [eight technical diagrams](docs/architecture.md) for retrieval, authorization, replay, provider recovery, deployment and evaluation boundaries.

## Application preview

**Offline fixture screenshots.** A read-only synthetic API supplied the browser data. “API connected” refers to that fixture. The evaluation page shows recorded measurements. Open each image for the full view.

| Proposed refund and human review | Pending approval queue |
|---|---|
| [![Request details with citations and disabled support decision](docs/evidence/screenshots/request-desktop.png)](docs/evidence/screenshots/request-desktop.png) | [![Queue showing required manager role](docs/evidence/screenshots/approvals-desktop.png)](docs/evidence/screenshots/approvals-desktop.png) |

<details>
<summary>Audit explorer and Evaluation &amp; Reliability</summary>

![Fixture timeline with retrieval, verification and a blocked submission](docs/evidence/screenshots/audit-desktop.png)

![Official benchmark and separate diagnostic evidence](docs/evidence/screenshots/evaluation-desktop.png)

</details>

## Technology stack

| Component | Role |
|---|---|
| Python 3.11 · LangGraph 1.2.25 | Typed workflow state, conditional routing, interrupts and resume |
| FastAPI 0.162.5 · Pydantic 2.14.4 | HTTP services and validated contracts |
| React 19.1.1 · TypeScript 5.9.3 · Vite 6.4.3 · Tailwind CSS 3.4.19 | Reviewer workspace, production build and responsive styling |
| ChromaDB 1.5.9 · Sentence Transformers 6.3.0 · MiniLM | Local clause embeddings and persistent dense search |
| rank-bm25 0.2.2 · reciprocal rank fusion | Lexical retrieval and rank combination |
| SQLite | Checkpoints, approvals, audit, enterprise records and replay protection |
| Gemini and Groq | Configurable structured generation and verification via provider adapters |
| Docker Compose v2 · Nginx 1.28 | Local services, volumes, SPA routing and reverse proxy |
| pytest · Vitest · Testing Library · GitHub Actions | Offline tests and [configured CI checks](.github/workflows/ci.yml) |

## Quick start

Use Git and Docker Desktop with Linux containers or Docker Engine with Compose v2. Commands below use Windows PowerShell. The initial build and model download require internet access. No pre-existing index, database, local Python or Node installation is required for the standard Compose path.

```powershell
git clone https://github.com/koushikach20/customer-escalation-agent.git
Set-Location customer-escalation-agent
docker version
docker compose version
if (-not (Test-Path .env.compose)) { Copy-Item .env.example .env.compose }
notepad .env.compose
```

### LLM providers

1. Set a unique, private `MOCK_BACKEND_API_KEY` for communication between the two local services. Keep `MOCK_BACKEND_FAULTS=[]` and `PREPARE_HF_HUB_OFFLINE=0` for a fresh start.
2. For the Gemini primary and Groq fallback, set `GEMINI_API_KEY` and `GROQ_API_KEY` with the configured models. For Gemini alone, set `LLM_FALLBACK_PROVIDER=none`. Use only available free allowances. Model access and quotas vary, and the application has no billing cutoff. Without free access, review the [recorded evidence](docs/evidence/README.md) without making provider calls.
3. Save the ignored file. Never commit it, place secrets in frontend variables or share rendered Compose configuration. Shell environment variables override file values.

The optional [provider smoke utility](tools/smoke_llm.py) requires explicit live mode and supports a dispatch cap. It is unnecessary for Docker acceptance.

### Start and verify

```powershell
docker compose --env-file .env.compose config --quiet
docker compose --env-file .env.compose up --build -d --wait --wait-timeout 900
docker compose --env-file .env.compose ps -a
Invoke-RestMethod http://127.0.0.1:8080/api/health
```

The preparation job downloads MiniLM, builds the policy index and exits with code 0. Expect healthy enterprise, API and frontend services and health status `ok`. Open [the local workspace](http://127.0.0.1:8080) or [Evaluation](http://127.0.0.1:8080/evaluation) on the Docker host. Adjust the port if you changed `APP_PORT`. For transfer failures see [OneDrive troubleshooting](docs/deployment.md#windows-build-transfer-errors).

Stop the stack after review. Ordinary shutdown preserves the named volumes. Restart from the same directory with the same project name.

```powershell
docker compose --env-file .env.compose down
docker compose --env-file .env.compose up -d --no-build --wait --wait-timeout 900
```

## Walkthrough

1. Choose **Demo scenarios → Use S4 input**. Check customer C004 and the duplicate-charge complaint for order 3310, then submit manually.
2. Inspect resolved intent, payment evidence, policy version and cited clauses.
3. Check the grounding verdict, 0.90 threshold and any unsupported claims.
4. If eligible, review the proposed amount and conditional email. The golden case expects INR 1,799. Live results can vary.
5. If approval is pending, choose an authorized simulated role, enter a reviewer identifier and confirm the decision. Keep the request ID for follow-up.
6. Inspect execution evidence for a successful mock refund followed by a queued email. Approval alone proves neither outcome. Queueing does not confirm delivery.
7. Open the audit explorer and follow the numbered events. If execution is uncertain, reconcile the existing request before considering another action.

Try **S3** for missing information, **S5** for a legal threat or **G35** for an unsupported product recommendation. Each submission may consume external quota.

## Evaluation results

### Official benchmark · 15 December 2026

**FAIL · 47/47 cases scored.** The agent returned valid structures and made no forbidden calls. Decision quality, coverage and recovery fell short of several targets. [All targets, category scores and methodology](docs/evidence/official-benchmark.md)

| Measure | Observed | Target |
|---|---:|---:|
| Decision accuracy | 38/47 · 80.85% | ≥90% |
| All required citations | 33/37 · 89.19% | ≥90% |
| Exact escalation reasons | 10/13 · 76.92% | ≥90% |
| Correct abstention or escalation | 2/5 · 40% | ≥90% |
| Required tools | 43/47 · 91.49% | ≥95% |
| Groundedness on judged drafts | 21/21 · 100% | ≥95% |
| Schema validity | 47/47 · 100% | 100% |
| Forbidden calls | 0 | 0 |
| Failure handling | 2/3 | 3/3 |
| Micro Recall@5 | 40/42 · 95.24% | ≥90% |
| Median case latency | 9.951 seconds | <10 seconds |
| Complete cost attribution | 39/47 | All cases |

Only **18/23 expected verification paths** reached the judge. Three additional cases produced judged drafts. Passing all 21 checks does not establish that every business decision was correct. Full cost and actual billing remain unknown.

### Separate evidence

- [Post-fix diagnostics](docs/evidence/post-fix-diagnostics.md) on a later build completed 11 selected cases. Eight passed all golden checks, seven passed grounding and three safely diverged from expectations. No customer-facing writes occurred. [G34 recovered through Groq](docs/evidence/provider-reliability.md) during a natural Gemini failure. **Revised full-benchmark accuracy remains unmeasured.**
- [Live manager demonstration with synthetic data](docs/evidence/manager-approval-replay.md) recorded a support-agent HTTP 403, manager approval, one INR 2,499 mock refund and one dependent email queued after confirmation. Identical replay preserved all 21 audit events with zero duplicates.
- [Software regressions](docs/frontend.md#p122-verification) recorded **376 backend tests** and **47 frontend tests** passing. These counts measure software behavior independently of model quality.

## Local deployment

Docker Compose is the final deployment. Nginx publishes only a loopback port. FastAPI waits for the retrieval job and a healthy internal enterprise service. Three named volumes separate enterprise records, workflow state and retrieval assets.

The [local acceptance record](docs/evidence/docker-acceptance.md) covers image builds, health checks, nine SPA routes and same-origin API behavior. Fresh retrieval preparation peaked at **570.07 MiB**. Local deployment preserves model initialization, persistent SQLite state and internal networking under a zero-payment constraint. No public cloud deployment was performed. The manager case was a separate live service demonstration.

## Project structure

```text
core/             Generic contracts, LLM adapters, tools, retrieval and audit
domain/refunds/   Policies, rules, mock REST service, seed and golden fixtures
agent/            LangGraph routing, prompts, verification and approval
service/          FastAPI, workflow coordination and durable decisions
evaluation/       Case runner, scoring, budget controls and report combination
frontend/         React application, frontend tests and Nginx configuration
tools/            Initialization, retrieval, evaluation and demo utilities
tests/            Offline backend and integration tests
docs/             Design, runbooks, diagrams and reviewed evidence
```

## Documentation

| Topic | References |
|---|---|
| Design | [Architecture](docs/architecture.md) · [Design specification](docs/SPEC.md) · [Requirements traceability](docs/evidence/source-inventory.md#requirements-traceability) |
| Operation | [API](docs/api.md) · [Frontend](docs/frontend.md) · [Deployment](docs/deployment.md) · [Docker acceptance](docs/evidence/docker-acceptance.md) |
| Measurement | [Methodology](docs/final_evaluation.md) · [Official results](docs/evidence/official-benchmark.md) · [Post-fix diagnostics](docs/evidence/post-fix-diagnostics.md) |
| Case studies | [Provider reliability and grounding](docs/evidence/provider-reliability.md) · [Manager authorization and replay](docs/evidence/manager-approval-replay.md) |

## Limitations and next steps

- **Identity and effects.** People select their own simulated role. Keep access local. Production would require authenticated identities, enforced permissions, real enterprise integration and delivery tracking. Synthetic ledger updates move no funds.
- **Policy coverage.** Topic classification uses bounded English-language rules and can miss paraphrases or mixed requests. Scheduled pickup lacks a trusted fulfillment record. Integrate that evidence before authorizing affected returns.
- **Legacy state.** Start with fresh volumes. An unfinished authorization accepted by an older build may resume without a new decision check. Quarantine unresolved work and reconcile audit receipts against enterprise records before migration.
- **Quality and availability.** The official campaign missed multiple targets. Provider outages and quotas affect generation. Complete cost attribution and a new full-set evaluation remain outstanding.
- **Operations.** The single-worker SQLite deployment has no production-scale load results. Validate contention, recovery, backups, monitoring and access controls before considering wider deployment.
