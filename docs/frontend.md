# Frontend workflow

## P12.2 reviewer guide

See the [reviewed offline screenshots](evidence/README.md#reviewed-screenshots). Earlier preview folders and live run files are private local artifacts.

The React app lives in `frontend/`. Open **Evaluation** at `/evaluation` from the sidebar or follow the benchmark link on Overview. Dashboard counts use this browser's remembered IDs and API evidence. The approval queue is service-backed. Evaluation is independent of both.

- The December 15 historical benchmark retains its FAIL verdict, denominators, category breakdown, missing costs and source fingerprint. Only 18 of 23 expected paths reached verification. The 21 judged drafts include three other paths.
- The separate P11.5 investigation covers 11 unique cases on another build. Eight passed their full golden checks. Seven passed grounding. Revised full-set accuracy remains unmeasured.
- Expand recorded S1 for manager refusal, approval, mock refund, queued email and replay equality. G34 shows actual bounded retries and natural fallback. G17 separates the rejected draft and budget stop from its continuation. Controlled G47 remains failed.
- The test section reports software checks separately. P12.1 reconfirmed 376 backend tests, including the historically recorded 72 focused P11 checks. The backend suite was not repeated for this frontend-only checkpoint.

### P12.2 verification

All 47 frontend tests passed across five files using `npm.cmd test -- --maxWorkers=1 --minWorkers=1` in `frontend/`. The serial run avoids resource contention on the Windows host. TypeScript (`npm.cmd run typecheck`), ESLint (`npm.cmd run lint`) and the Vite production build (`npm.cmd run build`) passed. Browser inspection used headless Chrome with read-only synthetic API fixtures on loopback. Desktop and 390-pixel layouts covered Evaluation, request detail, the pending approval queue and audit explorer. Wide tables support horizontal scrolling. Screenshots are local review assets under `.cache/p122-preview/`. The connected indicator in these previews refers to the fixture server.

### Evidence maintenance

[Official results](eval_results.md), [post-fix investigation](final_evaluation.md) and [manager demonstration](manager_demo.md) are the repository references. The reviewed transcription in [evidence.v1.ts](../frontend/src/evaluation/evidence.v1.ts) uses the official summary dated 20261215T060252.135305Z, five P11.5 reports and the S1 comparison. Keep dates and build fingerprints with the correct population. For future revisions, review the source documents and preserve the existing historical verdict. Include only approved measurements, sanitized sequences and synthetic message text. Never bundle raw reports, runtime databases, local paths, credentials, provider bodies or unreviewed traces.

### Walkthrough

Use **Demo scenarios** to prefill S4 (duplicate), S5 (legal threat), S1 (manager review), S8 (injection), S3 (missing reason), S11 (version conflict) or G35 (unsupported laptop recommendation). Submission stays manual. S11's historical approval expectation differs from the revised clarification about condition and packaging. Scheduled pickup cannot be verified. Actual live results can vary.

Request detail explains hybrid retrieval and distinguishes candidate hits from final citations. Grounding shows the 0.90 threshold when judged. Approval authorizes a proposal. Only matching receipts establish execution. A prepared dispatch can still be unconfirmed and queued mail has no delivery confirmation. The simulated reviewer selector is not identity authentication. Insufficient authority disables submission. Edits require reverification.

The audit explorer preserves original event numbers through filtering. Expand an event for technical details. Counts describe enterprise tool attempts. Live provider labels are partial and do not establish the complete retry history. The static page makes no evaluation requests and provides no execution controls.

## Historical frontend checkpoints

The remaining notes describe earlier versions, their scenario sets, test counts and outstanding work at the time. See the reviewer guide above for current behavior.


The branch started at the R3 merge, `1736a6a`, with no existing UI directory. The FastAPI application factory builds a persistent LangGraph workflow backed by SQLite checkpoints and ordered audit events. The frontend uses the service only. The [R3 presentation contract](api.md#presentation-contract-for-p9) and [conditional acceptance](eval_results.md#r3-final-conditional-acceptance) apply.

## API capability matrix

| Capability | Verified endpoint and input | Output and availability |
| --- | --- | --- |
| Health | GET /health | Supported. JSON object with status equal to ok. Indicates the FastAPI service is reachable. |
| Submit and resolve | POST /resolve with text, optional request_id, customer_id and submitted_by | Supported. ResolveResponse contains request_id, status, nullable resolution, approval, verifier and error. The request waits for the workflow. |
| Recover or look up | GET /requests/{request_id} | Supported. Latest ResolveResponse. Reads can advance recovery and process expiry. |
| Request listing and filtering | None | Unavailable. |
| Approval lookup | GET /requests/{request_id} | Supported via the nullable approval in ResolveResponse. No standalone approval detail endpoint. |
| Approval queue | GET /approvals?status=pending | Supported. ApprovalRequest array, with approved, rejected, edited and expired filters also available. Entries include role, status, created_at, nullable expires_at and risk summary. |
| Reviewer role | X-Role on POST /approvals/{approval_id}/decision | Required. support_agent or manager. Manager can act on support-agent approvals. Body approver is a declared reviewer identifier. |
| Approve, reject, edit | POST /approvals/{approval_id}/decision with matching approval_id, decision, approver, optional comment and edited_args for edit | Supported. Updated ResolveResponse. Only amount and customer_message may be edited, subject to role, evidence, risk and grounding checks. An increase needs a new resolution. |
| Audit trace | GET /requests/{request_id}/trace | Supported. Ordered AuditEvent array with event_id, request_id, ts, type, actor and event-specific payload. |
| Intent extraction and grounding | ResolveResponse.resolution and .verifier plus request trace | Intent type, confidence, and missing information come from the resolution. Trace exposes parse provider and confidence. The complete ParsedIntent object is private. Verifier contains its own score, verdict, claims and checked_at when available. |
| Policy citations | ResolveResponse.resolution.policy_citations through POST /resolve or GET /requests/{id} | Supported citation identifiers, section, chunk ID and nullable version. The policy retrieval event records success and hit counts. No policy text endpoint. |
| Enterprise evidence | ResolveResponse.resolution.tool_evidence plus request trace | Supported tool name and call ID. Trace exposes call attempts and failure codes. No full enterprise record endpoint on FastAPI. |
| Refund receipt | GET /requests/{id}/trace | Supported via action_executed, actor tool:issue_refund, outcome confirmed, matching request and action key, and receipt.status succeeded. Receipt includes ID, order, amount, key and issued time. |
| Email receipt | GET /requests/{id}/trace | Supported separately through matching tool:send_customer_email confirmed event. Receipt contains message ID and queued, sent or failed status. |
| Ticket receipt | GET /requests/{id}/trace | Supported via action_executed, actor tool:create_escalation_ticket, idempotency key and receipt with ticket_id and open status. The ticket event omits the outcome field. |
| Dashboard aggregates | None | Unavailable. The approval queue alone cannot provide workspace-wide metrics. |
| Submission replay | POST /resolve with original ID and identical validated input | Supported. Returns or resumes stored workflow. Different input under the same ID yields 409. |
| Decision replay | POST same approval decision with matching body and valid role | Supported. Settled identical replay returns current state. A different decision conflicts. Audit and enterprise writes use durable idempotency keys. |
| Errors | FastAPI JSON detail and applicable headers | 403 missing or insufficient role, 404 unknown record, 409 conflict, 410 expiry, 422 invalid input or edit, 503 busy or unavailable dependencies. Validation detail may be an array. Busy or audit outage provides Retry-After. Also handle unexpected HTTP responses, transport failures and local timeouts. |

Browser-local workspace history is scoped to the configured API and retains at most 50 request IDs with first-attempt timestamps. Complaint and customer context from a successful submission stay in current-session memory only. Request lookup does not return the original payload. There is no cross-browser or global request listing.

## Architecture and local startup

`frontend/` contains the Vite and Tailwind configuration, strict TypeScript, React Router routes, a TanStack Query provider, typed FastAPI models and transport, shared UI components, and Vitest/Testing Library tests. Recharts is deferred until supported data warrants charts.

From the repository root in PowerShell, start the mock backend and FastAPI separately as documented in [API setup](api.md). Then in a separate terminal run:

```powershell
Set-Location .\frontend
npm.cmd ci
npm.cmd run dev
```

Open the URL printed by Vite. The default browser base is `/api`, proxied to `http://127.0.0.1:8000`. For the isolated R3 service, set `$env:API_PROXY_TARGET = 'http://127.0.0.1:18080'` before starting Vite. The frontend can open with FastAPI stopped and will show API unavailable. The health indicator polls every 30 seconds with a five-second timeout. Production hosting needs an SPA fallback and routing for the API prefix, or a configured `VITE_API_BASE_URL` and FastAPI CORS.

## Review the request lifecycle

1. In **New request**, choose **S4 Duplicate charge** or **S5 Legal threat** to populate the form, then submit explicitly. The UUID is assigned before the POST and shown during processing. If a submission has an uncertain outcome, use **Check saved request**. An explicit resubmission after a 404 uses the same ID and payload. Refresh and lookup issue GET only.
2. For an eligible S4, inspect the resolution, grounding, evidence and exact conditional email before opening the proposal from **Approvals** or the request detail. Enter a synthetic reviewer identifier and select the appropriate demo role. **Review decision** previews the action, and **Confirm** sends it. Rejection closes the proposal. Edit replaces the refund amount, executable email body or both, subject to server re-verification. Increases require a new resolution.
3. Review **Execution evidence** and the ordered audit. Successful refunds require a matching confirmed succeeded receipt. Email and ticket receipts are shown separately. A queued email indicates a mock queue entry. An accepted proposal without a receipt remains unconfirmed, and a later email failure preserves a confirmed refund. After an ambiguous decision or a conflict, refresh before taking another action.
4. For S5, inspect the mandatory escalation, inapplicable verifier and open internal ticket without any customer write. A generated customer message is displayed separately as preview content. The timeline uses UTC and preserves persisted event order.

The P9.2/P9.3 offline Chrome integration used the real FastAPI app factory with the existing `tests.test_approval_api.Scenario` fixture. The fixture used seeded SQLite data, in-process ASGI enterprise tools and FakeLLM with scripted S4 duplicate-charge and S5 legal-threat inputs. A policy stub returned the two relevant citations. S4 produced a succeeded refund and a queued email after browser confirmation. S5 produced only an open internal ticket. Rejection, edit and failure paths are exercised by mocked frontend tests and the backend suite.

## Workspace data and verification

- **Overview** counts indexed browser-local IDs, completed and escalated workflow states, and needs-information decisions. Needs information can overlap with completed. The approval queue count comes separately from the backend pending filter and can include IDs outside this browser.
- **Execution metrics** reuse the request detail matcher and deduplicate by refund, message or ticket ID. Email queued and sent are separate. No currency aggregation is shown. Coverage indicates how many locally indexed requests supplied a response and a trace. An incomplete count displays an observed lower bound or unavailable when no result is known.
- **History** filters API-backed request rows locally. Successful detail lookups add unknown IDs to the index. The recorded index time is browser metadata. Complaint and customer details are held only in memory after a successful submission.
- **Audit explorer** accepts a saved or manual ID. Its URL retains the selected request. The explorer filters actual event types, keeps persisted order, and presents expandable JSON and recorded provider attribution. It shares the request detail timeline.
- **Demo library** provides S4, S5, S1, S8, S3 and S11 from the golden cases. Selecting a scenario fills the form and leaves submission to the operator.

TanStack Query shares request and trace caches with detail views. The frontend caps concurrent request and trace reads at four. Workspace request and trace freshness windows are 30 and 60 seconds respectively. Dashboard refresh requests current workflow and queue state and reloads workspace audit sources. The views make GET calls only. FastAPI may resume previously recorded recovery or process expiry on a read.

Run the frontend checks from `frontend`.

```powershell
npm.cmd run typecheck
npm.cmd run lint
npm.cmd run test
npm.cmd run build
```

From the repository root, run `git diff --check` and `& .\.venv\Scripts\python.exe -m pytest -q`.

### P9.4/P9.5 offline acceptance

Chrome exercised the production bundle through Vite preview on 15175 and FastAPI on 18182. The existing `Scenario` fixture used scripted FakeLLM responses, two relevant policy stubs, in-process ASGI enterprise tools and fresh isolated SQLite databases. The browser submitted S4, verified the INR 1,799 proposal and reviewed it through the actual approval queue. The audit returned a successful refund followed by a queued mock email. S5 returned only an open legal-threat escalation ticket. The dashboard showed two local requests, one completed and one escalated, with one successful refund, one queued email, zero sent emails and one ticket. History and direct reload reopened the actual request, and the explorer showed the ordered trace with FakeLLM provider attribution. Desktop and 500-pixel views were inspected.

### Manual live browser acceptance completed

The operator reported running the React frontend through Vite and the actual FastAPI application on December 12, 2026, with real hybrid retrieval, Gemini 3.5 Flash-Lite primary, Groq GPT-OSS 120B configured as fallback, LLM caching disabled, and fresh isolated synthetic databases. The retained evidence in the ignored `.cache/p9-live-412c2e9b4c0c4b198b93886f5dc30909/` directory was checked using the JSON exports and inspection copies of the checkpoint, audit and enterprise SQLite databases, including the checkpoint WAL.

| Record | Verified outcome |
| --- | --- |
| S4 initial proposal `648a9147-5132-4551-9bac-6b76a95734cb` | C004, order 3310, eligible for INR 1,799 with support-agent approval. The proposal cited duplicate-charge-policy v1 sections 1.1, 1.2 and 2.1. Order, shipment, payments, refund history and policy search each ran once. Gemini parsed intent and performed both graph verification passes. The first verdict at 10:42:01.392484 UTC failed at 0.80 with one unsupported claim. The bounded redraft passed at 1.00 with zero unsupported claims at 10:42:04.435340 UTC. Approval was requested 8.726 seconds after receipt. The exported resolution and retained audit end at `pending_approval`, with no recorded decision or execution for this ID. |
| S4 completed execution `caa96240-ae61-4a77-8a97-d23c7a231398` | A separate submission for the same C004/order 3310 complaint carried the actual decision and receipts. Gemini parsed intent and the initial graph verifier passed at 1.00. The recorded support-agent decision was `edit`, with `amount` and `customer_message` listed as edited fields. The amount stayed INR 1,799. The human edit re-verification passed at 1.00 with zero unsupported claims. The edit event carries no provider attribution. |
| S5 legal threat `5ca9139a-6c70-4f37-9541-06c0255b3086` | C005, order 2207. Gemini parsed intent and the mandatory risk check recorded `legal_threat`. Final status was `escalated`, with escalation-matrix v3 §1.1 cited and internal ticket `8a4f7584-cddc-461d-bb13-d83c932ffd7f` open. The ticket matched the enterprise row. There was no approval request or decision, verifier result, refund or customer email action for S5. |

The initial S4 export contains email wording that still says authorization is pending. For the completed S4 request, the stored email body exactly matches the accepted replacement and omits the pending-authorization wording. In the completed request audit, the edit was recorded at 16:39:02.194757 UTC, the matching successful refund `888dae77-78ef-4d3b-add5-32d83a6b3cff` at 16:39:02.263419 UTC, and the matching queued email `502fa355-03fe-4f9e-b7ca-9735f89c6f51` at 16:39:02.319361 UTC. The response recorded `completed` at 16:39:02.329371 UTC. Both receipt keys matched the accepted plan and the enterprise rows. The queued email establishes mock queueing only.

The operator also reported checking dashboard counts, request history, audit navigation and reload persistence. Those browser interactions were reported by the operator. Independent inspection for this closure covered the retained records. P9 is accepted for the S4 and S5 browser workflows. The full golden benchmark remains pending. The last verified test results are 39 frontend tests and 331 backend tests. No test or evaluation was rerun for this documentation-only closure.

## Manual live browser acceptance (PowerShell)

Use a fresh PowerShell terminal at the repository root. Keep the existing provider keys in the private backend configuration. Use the locally available policy index and the same `CHROMA_DIR` and `EMBEDDING_MODEL` used to build it. These commands enable real retrieval with the cached embedding model and require neither an index rebuild nor a golden evaluation.

```powershell
$repo = (Get-Location).Path
$python = (Resolve-Path -LiteralPath '.\.venv\Scripts\python.exe').Path
$ErrorActionPreference = 'Stop'
if (Get-NetTCPConnection -State Listen -LocalPort 18080,18081,15175 -ErrorAction SilentlyContinue) {
    throw 'A demonstration port is occupied. Free the port or update the corresponding runbook URLs before continuing.'
}
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
$env:LLM_PRIMARY_PROVIDER = 'gemini'
$env:GEMINI_MODEL = 'gemini-3.5-flash-lite'
$env:LLM_FALLBACK_PROVIDER = 'groq'
$env:GROQ_MODEL = 'openai/gpt-oss-120b'
$env:GROQ_RESPONSE_FORMAT = 'auto'
$env:LLM_CACHE = 'false'
$demo = (New-Item -ItemType Directory -Path (Join-Path $repo ('.cache/p9-live-' + [guid]::NewGuid().ToString('N')))).FullName
$env:MOCK_BACKEND_DB = Join-Path $demo 'enterprise.db'
$env:CHECKPOINT_DB = Join-Path $demo 'checkpoints.db'
$env:AUDIT_DB = Join-Path $demo 'audit.db'
$env:MOCK_BACKEND_URL = 'http://127.0.0.1:18081'
$env:MOCK_BACKEND_API_KEY = [guid]::NewGuid().ToString('N')
$env:MOCK_BACKEND_FAULTS = '[]'

& $python -m domain.refunds.mock_backend.seed --db $env:MOCK_BACKEND_DB
if ($LASTEXITCODE -ne 0) { throw 'Seeding the isolated backend failed.' }
$backendJob = Start-Job -ArgumentList $repo,$python -ScriptBlock {
    param($repo, $python)
    Set-Location -LiteralPath $repo
    @'
import uvicorn
from core.config import Settings
from domain.refunds.mock_backend.api import create_app

settings = Settings.from_env()
uvicorn.run(create_app(settings.mock_backend_db, settings), host="127.0.0.1", port=18081)
'@ | & $python -
}
$apiJob = Start-Job -ArgumentList $repo,$python -ScriptBlock {
    param($repo, $python)
    Set-Location -LiteralPath $repo
    & $python -m uvicorn service.main:create_app --factory --host 127.0.0.1 --port 18080
}
```

Keep that terminal open. Check startup with `Receive-Job -Job $backendJob,$apiJob -Keep -ErrorAction Continue`. FastAPI can require significant cold initialization time to load the embedding model and warm the local policy index. The health endpoint may be unavailable during this time. Wait for the application startup completion message, then confirm `(Invoke-RestMethod 'http://127.0.0.1:18080/health').status` returns `ok`. If either job exits or reports a startup error, inspect the job output and existing index and model configuration before continuing.

In a **separate terminal** at the repository root, run:

```powershell
Set-Location .\frontend
$env:API_PROXY_TARGET = 'http://127.0.0.1:18080'
$env:VITE_API_BASE_URL = '/api'
npm.cmd ci
npm.cmd run dev -- --host 127.0.0.1 --port 15175 --strictPort
```

Verify `(Invoke-RestMethod 'http://127.0.0.1:15175/api/health').status` returns `ok` from another shell. Open `http://127.0.0.1:15175` in a fresh private window. For a repeated run, close all private windows first or choose a new frontend port and update the URLs. Local history is scoped by browser origin and API base. Reusing an origin after switching databases may produce rows with an unknown-request error. A fresh browser origin isolates the local index and leaves backend records intact.

1. Use **Demo scenarios → Use S4 input**. Confirm customer `C004` and order `3310`, then submit. Record the request ID. Inspect the returned reasoning, citations, payment evidence, verifier score and exact conditional email. Stop before approval if the result is unexpected, the verifier did not pass, or the proposed amount, recipient, or copy is wrong. There must be no refund or email receipts yet.
2. For a verified eligible INR 1,799 proposal, open it from **Approvals** and use **Support agent** with a synthetic reviewer identifier such as `p9_reviewer`. Review and confirm. Inspect the matching successful refund and separate queued mock email with its delivery marked unconfirmed. If execution is uncertain, retain the request ID and inspect the audit before considering any further action.
3. Reload the detail URL and reopen it from **Request history**. Check the dashboard against the current local coverage and the separate backend queue. Open **Audit explorer** from the detail page. Inspect provider attribution on parse and verification events where present, approval before the refund, and the refund before the queued email. Record any observed fallback provider.
4. Use **Demo scenarios → Use S5 input** and submit customer `C005`, order `2207`. Confirm mandatory legal-threat escalation, an open internal ticket, and no approval, refund or email execution. Check the escalated row and the ticket count on the dashboard and inspect the trace.
5. Retain the two request IDs, relevant screenshots, and actual trace JSON in the isolated `$demo` directory. For example, set `$s4Id` and `$s5Id` to the real browser IDs and run the following from the server terminal:

```powershell
foreach ($id in @($s4Id, $s5Id)) {
    $trace = Invoke-RestMethod "http://127.0.0.1:18080/requests/$id/trace"
    ConvertTo-Json -InputObject $trace -Depth 20 | Set-Content -Encoding UTF8 (Join-Path $demo "$id-trace.json")
}
```

Stop Vite with **Ctrl+C** in the frontend terminal. In the server terminal, run `Stop-Job -Job $apiJob,$backendJob` and retain `$demo`. S1 remains optional because its final R3 live regression failed grounding and live behavior varies. The [R3 presentation contract](api.md#presentation-contract-for-p9) applies throughout.

## P10 handoff and limitations

- Build the frontend with Node/npm, `npm.cmd ci` and `npm.cmd run build`. Serve `frontend/dist`, route same-origin `/api` to FastAPI with the prefix stripped, and provide an SPA fallback for direct request and audit URLs.
- Configure FastAPI and the mock enterprise backend as separate services. Set the backend URL and shared mock backend key on the services. Keep Gemini and Groq credentials and model configuration server-side. Use the policy index with the embedding model that built it, and make the required model files available to the API.
- Persist the enterprise, checkpoint and audit SQLite databases. Account for SQLite WAL files in backup and restore. Allow for cold initialization in startup probes and use `GET /health` and the proxied `/api/health` to verify availability.
- CI should use the frontend lockfile and run typecheck, lint, tests and a production build. Run the backend suite with the pinned dependencies and explicit virtual-environment Python, using fake providers. Packaging and deployment are P10 work.

History remains browser-local. FastAPI has no global request listing or aggregate endpoint. The reviewer role header is a demo mechanism. Mock email queueing provides no evidence of external delivery. Execution-state-aware messaging remains deferred to P11. S1 still varies live, G47 verification and the full benchmark remain incomplete, and the documented retrieval limitations remain open. A more compact request-detail layout is optional polish. See the [R3 limitations](eval_results.md#conditional-acceptance-and-p11) and [P9 live evidence summary](eval_results.md#p9-live-browser-acceptance).
