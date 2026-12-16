# Repository and report sources

## Requirements and provenance

[Project specification v0.4](../SPEC.md) is the student-authored 5 December design. Sections 1–5 describe the problem, users, scope and examples. Section 6 supplies two early Mermaid diagrams and section 13 sets initial targets. Treat the build plan as historical. The supplied Incedo statement is quoted in the README. No official rubric, template or recording limit was supplied. The confirmed delivery plan is a GitHub repository with local Docker instructions, a comprehensive PDF and a recorded demonstration.

## Requirements traceability

The [original problem statement](../../README.md#original-problem-statement) is the user-supplied baseline. The complete employer-issued document and separate submission instructions remain unavailable. The table maps each clause to implementation and verification. A code path can exist while a target remains missed.

| Requirement | Implementation sources | Evidence and limits |
|---|---|---|
| Interpret a business request | [Parser](../../agent/nodes.py), [intent prompt](../../agent/prompts/parse_intent.md), [domain models](../../domain/refunds/contracts.py) | [Request fixture](screenshots/request-desktop.png) shows intent and confidence. [G37](post-fix-diagnostics.md) illustrates classification risk. |
| Reason across multiple steps | [Graph](../../agent/graph.py), [state](../../agent/state.py), [node routing](../../agent/nodes.py) | [Graph tests](../../tests/test_agent_graph.py) and [S1 chronology](manager-approval-replay.md). Overall decision accuracy was 38/47. |
| Retrieve enterprise knowledge | [Policy corpus](../../domain/refunds/policies/), [query context](../../domain/refunds/search_context.py), [version-scoped retrieval](../../domain/refunds/retrieval.py), [hybrid ranking](../../core/retrieval/__init__.py) | [Official results](official-benchmark.md) show recall 40/42 but complete citations on 33/37 applicable cases. |
| Invoke external tools and APIs | [Registry](../../domain/refunds/tools/registry.py), [backend tools](../../domain/refunds/tools/backend_tools.py), [mock REST API](../../domain/refunds/mock_backend/api.py) | [Tool tests](../../tests/test_tools.py) and [enterprise tests](../../tests/test_mock_backend_api.py). Required tools covered 43/47 cases. |
| Generate a structured response | [Core contracts](../../core/contracts.py), [refund contracts](../../domain/refunds/contracts.py), [draft](../../agent/resolution.py), [HTTP boundary](../../service/main.py) | [API](../api.md) and [47/47 schema-valid cases](official-benchmark.md). Valid structure alone cannot establish eligibility. |
| Human-in-the-loop approval | [Gate and edits](../../agent/approval.py), [durable store](../../service/storage.py), [resume](../../service/workflow.py), [execute_actions](../../agent/nodes.py), [review controls](../../frontend/src/workflow/Approvals.tsx) | [Approval tests](../../tests/test_approval_api.py) and [S1](manager-approval-replay.md) cover refusal, manager authorization and replay using simulated identities. |
| Hallucination checks | [Decision safeguards](../../domain/refunds/decision.py), [grounding](../../agent/resolution.py), [bounded redraft](../../agent/nodes.py) | [G17](provider-reliability.md) rejected a draft at 0.50. Only 18/23 expected verification paths reached the historical judge. |
| Evaluation metrics | [Runner](../../evaluation/runner.py), [scoring](../../evaluation/scoring.py), [combination](../../evaluation/combine.py), [UI evidence](../../frontend/src/evaluation/evidence.v1.ts) | [Full benchmark](official-benchmark.md) failed. [Later diagnostics](post-fix-diagnostics.md) used a different build. |
| Failure handling | [Provider configuration](../../core/llm/providers.py), [router](../../core/llm/router.py), [validation](../../core/llm/base.py), [budget](../../evaluation/budget.py), [audit](../../core/audit/__init__.py) | [G34 and G47](provider-reliability.md) show recovery and failure. Historical fault score was 2/3. |
| Deploy as a production-ready service | [Compose](../../compose.yaml), [backend Dockerfile](../../Dockerfile), [frontend Dockerfile](../../frontend/Dockerfile), [proxy](../../frontend/nginx.conf) | **Partial.** [Local acceptance](docker-acceptance.md) verified builds, routing and health. Production authentication, safe legacy migration and scale validation remain open. |

## Report assets

- [Final architecture](../architecture.md) contains eight standalone Mermaid figures in order — system boundaries, graph, retrieval, approval, provider routing, replay, deployment and evaluation. Use these for the implementation chapters. The original design diagrams are historical.
- [Test evidence](../frontend.md#p122-verification) records 376 backend and 47 frontend passes. [Evaluation methodology](../final_evaluation.md) explains budgets, costs, scoring and migration risks.
- [Reviewed screenshot index](README.md#reviewed-screenshots) identifies the five fixture PNGs and the remaining live recording needs. Keep offline images separate from [recorded manager evidence](manager-approval-replay.md).

## Trace the implementation

| Topic | Authoritative source and use |
|---|---|
| Runtime and packaging | [Compose](../../compose.yaml), [backend image](../../Dockerfile), [web image](../../frontend/Dockerfile), [Nginx](../../frontend/nginx.conf) and [startup](../../tools/container_startup.py). Nginx serves React and proxies to one FastAPI worker. The API uses an internal enterprise service and shared local retrieval assets. |
| Versions | Python 3.11, FastAPI 0.162.5, LangGraph 1.2.25, ChromaDB 1.5.9 and Sentence Transformers 6.3.0 in [runtime pins](../../requirements.txt) and [CPU Torch 2.14.1](../../requirements-cpu.txt). Node 22 builds React 19.1.1 with Vite 6.4.3. See [manifest](../../frontend/package.json) and [lockfile](../../frontend/package-lock.json). Nginx 1.28 serves the build. |
| Request boundary | [API](../api.md) and [service](../../service/main.py). GET /health, POST /resolve, GET /requests/{id}, GET /requests/{id}/trace, GET /approvals and POST /approvals/{id}/decision. Browser calls use the /api prefix. |
| Agent | [Graph](../../agent/graph.py) and [nodes](../../agent/nodes.py) parse intent, gather evidence, check hard rules and gaps, draft a resolution, verify it and route to review or termination. [Domain contracts](../../domain/refunds/contracts.py) define outputs. |
| Policy evidence | [Hybrid retrieval](../../core/retrieval/__init__.py) combines dense and BM25 rankings through reciprocal rank fusion. [Domain retrieval](../../domain/refunds/retrieval.py) scopes clauses by applicability. [Retrieval experiments](../retrieval_experiments.md) document ranking work. |
| Risk and execution | [Risk rules](../../domain/refunds/risk_policy.py), [approval logic](../../agent/approval.py), [workflow](../../service/workflow.py) and [mock service](../../domain/refunds/mock_backend/). Human review gates refunds and customer email. Only the scoped internal ticket path can execute automatically. Edits require verification. A dependent email waits for confirmed refund success. |
| Quality | [Tests](../../tests/), [golden set](../../domain/refunds/data/golden_set.json), [evaluation code](../../evaluation/), [development tools](../../tools/) and [CI](../../.github/workflows/ci.yml). Keep fixtures, policies, seeds, generators, scripts and dependency pins for reproducibility. |
| Presentation | [Frontend](../../frontend/src/), [workflow guide](../frontend.md), [screenshots and evidence](README.md) and [local acceptance](docker-acceptance.md). |

## Repository boundaries

Keep the application directories above, the policy corpus, [planted cases](../../domain/refunds/data/planted_scenarios.json), [seed](../../domain/refunds/mock_backend/seed.py), tests, packaging, lockfiles, example configuration, CI and developer commands. The project README and this evidence folder are the reviewer entry points. Detailed runbooks, design notes and historical experiments remain supporting engineering references. Earlier utilities support data generation, debugging or reproducibility. No tracked artifact was confirmed obsolete.

Local virtual environments, installed frontend packages, build output, test caches and bytecode are generated. Preserve the recording environment and cached model and index. Private configuration, databases, raw reports, browser previews and replay snapshots stay outside the submission. Retain the originals for provenance.

## Submission outline

**README** — project purpose and synthetic-data disclosure, annotated preview, report and video links once available, local quick start, architecture, scenario walkthrough, test commands, benchmark verdict and limitations, evidence index.

**PDF** — verified brief and traceability, business workflow, architecture and versions, synthetic enterprise data, graph and retrieval, grounding, human review and execution, UI and API, test strategy, evaluation methodology and official results, post-fix diagnostics, S1 replay, Docker acceptance, limitations, future work and evidence references.

Keep limitations visible. Roles are simulated, request history is browser-local, and email delivery is unverified. Live providers vary with availability and quota. Scheduled pickup lacks a trusted record. Complete cost and revised full-set accuracy remain unknown. There is no public cloud deployment.
