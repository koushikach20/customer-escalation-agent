# Frontend workflow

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

Chrome exercised the production bundle through Vite preview on 15175 and FastAPI on 18182. The existing `Scenario` fixture used scripted FakeLLM responses, two relevant policy stubs, in-process ASGI enterprise tools and fresh isolated SQLite databases. The browser submitted S4, verified the INR 1,799 proposal and reviewed it through the actual approval queue. The audit returned a successful refund followed by a queued mock email. S5 returned only an open legal-threat escalation ticket. The dashboard showed two local requests, one completed and one escalated, with one successful refund, one queued email, zero sent emails and one ticket. History and direct reload reopened the actual request, and the explorer showed the ordered trace with FakeLLM provider attribution. Desktop and 500-pixel views were inspected. Live provider execution remains manual.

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

Keep that terminal open. Check startup with `Receive-Job -Job $backendJob,$apiJob -Keep`. When the API has warmed the local policy index, `(Invoke-RestMethod 'http://127.0.0.1:18080/health').status` should be `ok`. If startup fails, inspect the job output and the existing index and model configuration before continuing.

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

Package the Vite build separately from the service and route `/api` to FastAPI on the same origin. Preserve SPA routing for direct request and audit links. Keep provider settings, retrieval files and SQLite data on the server side. Persist the checkpoint and audit databases together and retain the enterprise database used for the demo. The current demo role header requires an authentication design before exposing the service beyond an isolated demonstration. Global history and reporting require backend listing or aggregate contracts. Production packaging and the manual live browser run remain separate follow-ups.
