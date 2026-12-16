# Architecture and decision controls

[Project overview](../README.md) · [Requirements and source map](evidence/source-inventory.md) · [API contract](api.md) · [Local deployment](deployment.md)

The system has two distinct responsibilities. The agent builds a proposal from evidence. The service owns the decision record and controls when the verified proposal may execute. Each numbered figure is standalone Mermaid source for the report.

## 1. System boundaries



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

The arrows show runtime collaboration. [FastAPI startup](../service/main.py) constructs the provider router, policy worker, domain toolbox, graph and stores. The graph calls those injected dependencies. Generic [core infrastructure](../core/) has no dependency on refund policy. The domain owns business contracts, version scoping, tool definitions and risk rules.

The browser retains a local request index. The service owns the durable request, checkpoint and approval data in one SQLite database and the ordered audit in another. The mock enterprise service owns the synthetic business records and write ledger. Provider adapters make outbound requests for model generation. Retrieval embeds the query locally.

## 2. Graph and terminal paths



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

Node identifiers follow [build_graph](../agent/graph.py). START and END are graph boundaries. The six work nodes from parsing through the approval gate share a step limit. Reaching the limit routes to escalation. The gate, wait and execution edges above describe a service with a checkpointer. Without one, the evaluation graph can return a pending proposal directly from the gate.

- **Evidence and coverage.** [Node logic](../agent/nodes.py) permits early clarification. After collection, mandatory rules take priority over the [bounded topic check](../domain/refunds/coverage.py). Existing escalation reasons take priority over missing fields. The escalation node can attempt a narrowly authorized internal ticket. A confirmed ticket requires its own receipt.
- **Draft and verification.** [Resolution generation](../agent/resolution.py) allows at most one schema repair per draft. A structurally valid draft can still fail deterministic evidence checks or grounding. One redraft can use verification feedback if no escalation reason already applies. A second failure escalates. A judge rate limit can end the loop earlier. Even a passing draft can request escalation or trigger a risk check on the proposed amount.
- **Review.** Non-eligible outcomes cannot authorize customer actions. A verified plan needing human authority pauses. Rejection ends without executing the proposal. On expiry the workflow escalates. A failed authorization attempt leaves the pending proposal available to an authorized reviewer.

## 3. Hybrid policy retrieval

```mermaid
flowchart TD
  P["Policy clauses and metadata"] --> V["MiniLM embeddings in Chroma"]
  P --> B["In-memory BM25 corpus"]
  Q["Request context and enterprise evidence"] --> T["Primary query and optional distinct focus query"]
  Q --> A["Allowed clause IDs when placement date is verified"]
  T --> D["Dense top candidates per query"]
  T --> L["Lexical top candidates per query"]
  V --> D
  B --> L
  A --> D
  A --> L
  D --> R["Reciprocal rank fusion per query"]
  L --> R
  R -->|One query| K["Resolve top policy hits"]
  R -->|Two queries| F["Fuse the two ranked lists"]
  F --> K
  K --> H["Check applicable evidence and topic coverage"]
  H -->|Draft path| C["Cited clauses and grounding checks"]
```

[Search context](../domain/refunds/search_context.py) supplies query terms. The [domain retriever](../domain/refunds/retrieval.py) scopes both channels using verified order placement when available. An absent date leaves the initial search unscoped. A historical delegation clause can explain why an older version applies. A delegation alone cannot establish eligibility.

The [shared retriever](../core/retrieval/__init__.py) combines **ranks**, avoiding direct comparison of embedding distance and lexical score. Production uses depth 40 and fusion constant 10. A distinct focused query adds a second list for query-level fusion. The default top five hits carry document, section, version and chunk identity. Retrieval recall measures candidates. Citation scoring measures the clauses actually included in the resolution.

## 4. Approval and dependent execution

```mermaid
sequenceDiagram
    actor Reviewer
    participant API as FastAPI
    participant G as Checkpointed graph
    participant S as Decision and audit stores
    participant E as Mock enterprise
    G->>S: Persist checkpoint and approval request event
    G-->>API: Pending approval
    Reviewer->>API: Decision and simulated role
    API->>API: Check simulated role, expiry and proposed edits
    alt Insufficient role
        API-->>Reviewer: HTTP 403, no authorization
    else Expired on access
        API->>S: Persist expiry
        API->>G: Resume for escalation
    else Authorized rejection
        API->>S: Persist rejection
        API->>G: Resume and close without customer writes
    else Approval or successfully reverified edit
        API->>S: Persist decision and exact verified plan
        API->>G: Resume with approval ID
        G->>S: Check authorized plan and record preparation
        G->>E: Issue keyed mock refund
        alt Confirmed successful refund
            E-->>G: Refund receipt
            G->>S: Persist confirmed outcome
            opt Dependent email in approved plan
                G->>S: Record email preparation
                G->>E: Queue approved message with its own key
                E-->>G: Email receipt or error
                G->>S: Record outcome
            end
        else Failed or uncertain refund
            G->>S: Record failure or uncertainty
            G->>G: Stop dependent work and escalate
        end
    end
```

[Approval logic](../agent/approval.py) selects the highest role required across the proposed actions. The [risk policy](../domain/refunds/risk_policy.py) defines demonstration thresholds and a 24-hour review window. Expiry is processed on access. The role comes from a simulated header. There is no authenticated identity provider.

The API validates amount and message edits before acceptance. An invalid edit leaves the existing proposal unapproved. Invalid edits cannot authorize execution. During [execution](../agent/nodes.py), the eligible decision, approval status, verifier pass, request ID and serialized resolution must agree with the durable plan. The audit store must be available. A later email failure leaves an already successful refund intact and requires follow-up. A queued receipt confirms storage only. See the [S1 chronology](evidence/manager-approval-replay.md).

## 5. Provider routing

```mermaid
flowchart TD
  C["Structured generation request"] --> P["Configured primary adapter"]
  P -->|Valid result| R["Return typed result and attribution"]
  P -->|Retryable unavailability| T{"Primary retries left?"}
  T -->|Yes| W["Backoff before retry"]
  W --> P
  T -->|No| F{"Fallback enabled?"}
  P -->|Nonretryable unavailability| F
  F -->|Yes| B["One fallback routing attempt"]
  B -->|Valid result| R
  F -->|No| X["Propagate failure to caller"]
  B -->|Unavailable| X
  P -->|Evaluation rate limit| I["Interrupt batch and retain partial evidence"]
  B -->|Evaluation rate limit| I
```

The [router](../core/llm/router.py) defaults to two primary retries with 0.25 and 0.5 second waits. Primary and fallback roles are configurable. The service tracks role cooldowns. Evaluation can latch a rate limit and stop before further dispatch. [Schema validation and cache handling](../core/llm/base.py) occur within adapter processing. An invalid structured response follows the repair policy separately from availability retries. A routing attempt and an actual HTTP dispatch can therefore have different counts.

Each generation stage routes independently. [G34](evidence/provider-reliability.md) used Gemini for parsing, Groq for drafting and Gemini for verification. The controlled G47 primary failures consumed no HTTP calls. The actual Groq request failed. Ordinary enterprise tool attempts in the live timeline cannot reconstruct this history.

## 6. Durable decisions and idempotent replay

```mermaid
flowchart TD
  A["Load request under serialized transition"] --> B{"Prior durable decision?"}
  B -->|Settled| C{"Same role and decision?"}
  C -->|Yes| D["Return saved state without new writes"]
  C -->|No| E["HTTP 409 conflict"]
  B -->|Unfinished| F["Resume recorded decision from checkpoint"]
  B -->|None| G["Validate new decision"]
  G -->|Accepted| H["Persist before resume"]
  H --> F
  F -->|Authorized action| I["Bind request, tool and canonical arguments"]
  I --> J{"Settled audit outcome?"}
  J -->|Yes| K["Honor recorded outcome"]
  J -->|No| L["Durably prepare keyed dispatch"]
  L --> M{"Enterprise ledger lookup"}
  M -->|New key| N["Commit business write and receipt together"]
  M -->|Matching fingerprint| O["Return original receipt"]
  M -->|Conflicting or legacy unbound key| P["Reject for reconciliation"]
  N --> Q["Persist audit receipt"]
  O --> Q
```

[Workflow coordination](../service/workflow.py) loads current state before comparing replay submissions. [Request storage](../service/storage.py) serializes transitions locally. Decision equality includes the role. The diagram follows the customer-write path after validation. Rejection, expiry and authorization errors are shown in Figure 4.

The [enterprise write path](../domain/refunds/mock_backend/api.py) binds the key to the action, payload fingerprint and receipt in its own transaction. That transaction cannot atomically commit the separate service audit. A failure after an enterprise commit can leave an unconfirmed outcome. Preserve the key, database and audit trail. Reconcile before attempting a replacement action.

**Migration warning.** An unfinished authorization from an older build can resume in `Workflow.current` without a new `prepare_decision` check. Quarantine legacy work, compare enterprise records with audit receipts and use fresh stores for demonstrations. See the [documented limitation](final_evaluation.md).

## 7. Docker Compose topology

```mermaid
flowchart LR
  U["Browser on Docker host"] -->|Loopback port 8080 by default| N["frontend · Nginx"]
  subgraph net["Default network"]
    N -->|HTTP api port 8000| A["api · one Uvicorn worker"]
    T["prepare-retrieval · one shot"]
  end
  A -->|Internal enterprise network only| E["enterprise · port 8001"]
  E --> DB[("Enterprise volume")]
  T --> R[("Retrieval volume")]
  R --> A
  A --> S[("API volume")]
  T -->|Initial model download| HF["Hugging Face"]
  A -->|Outbound HTTPS| L["Configured providers"]
```

[Compose](../compose.yaml) attaches the API to both networks. Enterprise joins only the internal network. Only the [frontend](../frontend/nginx.conf) publishes a host port. The preparation job populates Chroma and the model cache. The API starts after successful preparation and enterprise health, with offline model loading. Nginx waits for API health. Its SPA fallback handles direct browser routes while the proxy preserves API errors and disables upstream retries.

Enterprise SQLite, workflow state and model assets survive ordinary shutdown in separate volumes. The [acceptance record](evidence/docker-acceptance.md) distinguishes observed resource use, restart checks and fixture screens. This single-host configuration has no public endpoint or production load certification.

## 8. Evaluation populations

```mermaid
flowchart TD
  G["Frozen golden cases and scorer"] --> A["Original build · 11 official batches"]
  A --> C["Combine compatible records once per scored ID"]
  C --> O["47 of 47 scored · FAIL"]
  G --> B["Later build · five targeted batches"]
  B --> R["Retain interruptions and separate continuations"]
  R --> T["11 unique cases · 8 full golden passes"]
  T --> U["Revised full-set accuracy unmeasured"]
  S["Separate S1 service demonstration"] --> V["Authorization, ordered receipts and replay"]
  X["Offline regression suites"] --> Y["376 backend and 47 frontend tests"]
```

The [real evaluation adapter](../evaluation/agents/real.py) exercises proposals without resuming a human decision. [Scoring](../evaluation/scoring.py) uses applicable denominators. The [combiner](../evaluation/combine.py) keeps incompatible builds and diagnostics separate. The [official 21 judged drafts](evidence/official-benchmark.md) include only 18 of 23 expected verification paths. The [later diagnostics](evidence/post-fix-diagnostics.md) cannot replace failed official outcomes. The live S1 demonstration and automated tests answer different questions and contribute no benchmark cases.
