# Repository and report sources

## Requirements and provenance

[Project specification v0.4](../SPEC.md) is the student-authored 5 December design. Sections 1–5 describe the problem, users, scope and examples. Sections 6 and 13 supply two Mermaid diagrams and initial targets. Treat the build plan as historical. No original employer-issued brief, rubric, submission template or recording limit was located. Verify those against the original communication if available. The confirmed delivery plan is a GitHub repository with local Docker instructions, a comprehensive PDF and a recorded demonstration.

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
