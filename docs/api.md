# Refund resolver API

From the repository root, install the pinned requirements, configure the variables in [.env.example](../.env.example), and build the policy index from the repository root.

```powershell
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m domain.refunds.retrieval build
```

The index must exist before the service starts. Initial index building or embedding model preparation may download the configured model. After the index is available, start the seeded mock backend first and then the service in separate terminals.

```powershell
python -m domain.refunds.mock_backend.run
python -m uvicorn service.main:create_app --factory --port 8000
```

Set the same `MOCK_BACKEND_API_KEY` for both processes. Configure `MOCK_BACKEND_URL`, the provider model and credential variables, and the same `CHROMA_DIR` and `EMBEDDING_MODEL` used for the index build. Both SQLite service paths have local defaults. The backend seeds a missing database at startup. Keep that database for restart recovery. The service uses the configured LLM providers, policy index, and mock backend. Startup initializes and warms one shared policy retriever before serving requests. If a browser client uses a different origin, set `CORS_ORIGINS` to a comma-separated list of origins. The default permits same-origin requests.

| Endpoint | Result |
| --- | --- |
| `POST /resolve` | Run a `ResolveRequest` through the graph and return a `ResolveResponse`. Omit `request_id` to generate an ID or supply a stable ID for client retries. |
| `GET /requests/{id}` | Return the latest `ResolveResponse`. |
| `GET /requests/{id}/trace` | Return audit events in persistence order. |
| `GET /approvals?status=pending` | List pending approvals. Other filters are `approved`, `rejected`, `edited`, and `expired`. |
| `POST /approvals/{approval_id}/decision` | Apply an `ApprovalDecision` and return the updated `ResolveResponse`. |
| `GET /health` | Return `{"status":"ok"}` for a running API. |

Request IDs and reviewer IDs use letters, digits, underscores, and hyphens, starting with a letter or digit, up to 80 characters. Approval IDs use the `appr_` prefix. The decision body must carry the same approval ID as the URL. All decisions require `X-Role: support_agent` or `X-Role: manager`. Managers can act on support-agent approvals. The body field `approver` records the reviewer's declared identity in the audit trail. The role header and reviewer identity are demonstration inputs. Use a trusted environment for the demo. Production use needs authenticated identities, server-assigned roles, and access controls for request records and traces.

## Examples

The examples use curl in a POSIX shell. Approval examples show alternative decisions for the same pending request.

```sh
curl -sS -X POST http://localhost:8000/resolve -H 'Content-Type: application/json' \
  -d '{"request_id":"demo_s1","text":"Order #4821 arrived damaged, customer wants a refund."}'
curl -sS http://localhost:8000/requests/demo_s1
curl -sS http://localhost:8000/requests/demo_s1/trace
curl -sS 'http://localhost:8000/approvals?status=pending'
curl -sS -X POST http://localhost:8000/approvals/appr_demo_s1/decision \
  -H 'Content-Type: application/json' -H 'X-Role: manager' \
  -d '{"approval_id":"appr_demo_s1","decision":"approve","approver":"reviewer_1"}'
curl -sS -X POST http://localhost:8000/approvals/appr_demo_s1/decision \
  -H 'Content-Type: application/json' -H 'X-Role: manager' \
  -d '{"approval_id":"appr_demo_s1","decision":"reject","approver":"reviewer_1","comment":"Photo evidence missing"}'
curl -sS -X POST http://localhost:8000/approvals/appr_demo_s1/decision \
  -H 'Content-Type: application/json' -H 'X-Role: manager' \
  -d '{"approval_id":"appr_demo_s1","decision":"edit","approver":"reviewer_1","edited_args":{"customer_message":"We verified your eligibility for a refund."}}'
```

A verified eligible request can return `status: "pending_approval"`. The response contains the complete action plan under `resolution.proposed_actions`, its verification under `verifier`, and an `approval` object with the following shape (example values).

```json
{
  "approval_id": "appr_demo_s1",
  "request_id": "demo_s1",
  "tool": "issue_refund",
  "args": {
    "order_id": "4821",
    "amount": 2499.0,
    "reason_code": "damaged",
    "idempotency_key": "demo_s1:issue_refund:<arguments-hash>"
  },
  "risk_summary": "The delivery record has a timely damage report and photo.",
  "required_role": "manager",
  "status": "pending",
  "created_at": "2026-11-16T00:00:00Z",
  "expires_at": "2026-11-17T00:00:00Z"
}
```

The approval covers the complete verified action plan. The `tool` and `args` fields identify the action that determines the required role. The service derives actual dispatch idempotency keys. Edits can change `amount`, `customer_message`, or both. The service refreshes balance evidence, checks the acting reviewer's role against the original and edited proposals, and runs grounding verification on the edited content before accepting the decision. An increase above the original verified amount requires a new resolution. For damage, wrong-item, and change-of-mind proposals, an amount reduction needs a cited applicable item-price rule, a matching recorded line total, and a passing judge. The order lines must reconcile to the order total. Other reduced amounts require a new resolution. Duplicate-charge refunds must match a qualifying duplicate payment.

An unknown ID returns HTTP 404, an insufficient or missing role returns 403, a conflicting decision or reused request ID with different input returns 409, expiry returns 410, and invalid input or a failed edit validation returns 422. Unavailable edit verification or balance evidence returns 503. An identical accepted decision returns the current result without dispatching the actions again once execution has settled.

A request for which the agent needs more information can return this terminal response.

```json
{
  "request_id": "demo_missing",
  "status": "completed",
  "resolution": {
    "request_id": "demo_missing",
    "intent": "refund",
    "decision": "needs_info",
    "amount": null,
    "currency": "INR",
    "reasoning": "Please provide the missing information: order_id, reason.",
    "policy_citations": [],
    "tool_evidence": [],
    "confidence": 0.99,
    "requires_approval": false,
    "escalation_reasons": [],
    "missing_info": ["order_id", "reason"],
    "proposed_actions": [],
    "customer_message_draft": null
  },
  "approval": null,
  "verifier": null,
  "error": null
}
```

## Lifecycle and storage

- `completed` covers requests that require no action, approved or edited requests whose actions succeeded, and rejections. Check `approval.status` for the decision. A rejection closes the proposal, removes its proposed writes, and records whether the reviewer supplied a comment. New audit entries omit raw comments and unsupported-claim text. Existing stored audit rows remain as written.
- `escalated` covers mandatory reviews, expiry and execution failures. Expiry is processed on request lookup, trace lookup, re-submission, approval queue reads, or a decision submission with a valid role. At 24 hours, a pending approval expires and the internal escalation path attempts a ticket. The trace identifies expiry explicitly. The resolution uses the existing `tool_failure` handoff reason for expiry because the resolution contract has no expiry reason.
- The checkpoint database, `CHECKPOINT_DB`, stores request inputs, decisions, graph state, and interrupts. The audit database, `AUDIT_DB`, stores ordered events, including write attempts, receipts, and partial outcomes. A sibling `<checkpoint filename>.lock.db` serializes transitions across processes using the same local files. Lock acquisition waits up to five seconds and returns HTTP 503 with `Retry-After` if it cannot begin.
- The request ID, tool name, and canonical argument hash determine the dispatch key. The backend binds the key to its action, payload fingerprint, and receipt in the business write transaction. A matching replay returns the original receipt. A different action or payload returns HTTP 409 from the backend. Existing keys without fingerprints return 409 for manual reconciliation. Keep the original database. The first write adds the fingerprint table in place.
- The audit records a prepared attempt before each dispatch. An audit outage returns HTTP 503 with `Retry-After`. A failed preparation blocks dispatch. An outage after commit can leave the effect without an audit receipt until recovery. Prepared events show that dispatch was authorized and could occur. A confirmed event includes the receipt. An exhausted timeout or ambiguous error produces an explicit unknown outcome, blocks dependent writes, and opens a reconciliation ticket. The service keeps any earlier successful receipt.
- The checkpoint, audit, lock, and backend databases use separate transactions. On access after restart, a timely committed approval can resume even after its original expiry. An unaccepted expired approval escalates. Recovery uses the same key and retained SQLite files. A settled unknown outcome stays escalated for human reconciliation. The service has no background worker and relies on the mock backend's durable replay records.


## PowerShell examples

Run these from the repository root after starting the backend and service. The approval calls are alternatives for a pending request. To try each independently, submit a new request ID and use its returned approval ID.

```powershell
$api = 'http://localhost:8000'
$contentType = 'application/json'
$role = @{ 'X-Role' = 'manager' }

$submission = Invoke-RestMethod -Method Post -Uri "$api/resolve" -ContentType $contentType -Body (
    @{ request_id = 'demo_s1'; text = 'Order #4821 arrived damaged, customer wants a refund.' } | ConvertTo-Json
)
$requestId = $submission.request_id
Invoke-RestMethod "$api/health"
Invoke-RestMethod "$api/requests/$requestId"
Invoke-RestMethod "$api/requests/$requestId/trace"
Invoke-RestMethod "$api/approvals?status=pending"

$approvalId = $submission.approval.approval_id
if ($approvalId) {
    $decisionUri = "$api/approvals/$approvalId/decision"
    $approve = @{ approval_id = $approvalId; decision = 'approve'; approver = 'reviewer_1' }
    $reject = @{ approval_id = $approvalId; decision = 'reject'; approver = 'reviewer_1' }
    $edit = @{
        approval_id = $approvalId
        decision = 'edit'
        approver = 'reviewer_1'
        edited_args = @{ customer_message = 'We verified your eligibility for a refund.' }
    }
    Invoke-RestMethod -Method Post -Uri $decisionUri -Headers $role -ContentType $contentType -Body (
        $approve | ConvertTo-Json -Depth 4
    )
    # For a fresh pending request, use $reject or $edit in place of $approve.
}
```

## Offline testing

```powershell
python -m pytest -q tests/test_approval_api.py
python -m pytest -q
python -m ruff check .
```

The API tests inject FakeLLM, a policy lookup stub, an injectable clock and an in-process mock backend with a temporary database. They require no credentials or provider calls. Evaluation uses the same proposal graph without the service checkpointer or a decision record. A verified proposal may end at `pending_approval` during evaluation. The existing guarded-provider tests exercise that path offline.

## R3 live acceptance

Run from the repository root in PowerShell with the project virtual
environment active, the existing policy index and embedding model available
locally, and provider credentials configured privately. Use synthetic data.
The environment assignments apply to this shell and its child processes.

```powershell
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
$env:LLM_PRIMARY_PROVIDER = 'gemini'
$env:GEMINI_MODEL = 'gemini-3.5-flash-lite'
$env:GROQ_MODEL = 'openai/gpt-oss-120b'
$env:GROQ_RESPONSE_FORMAT = 'auto'
$env:LLM_CACHE = 'false'
$env:LLM_FALLBACK_PROVIDER = 'none'
```

This reproduces the completed conditional acceptance demonstration for S4 and S5. The
latest S1 regression and both G47 runs are historical evidence. The
manager-level live API demonstration and complete fallback workflow are
deferred to P11. See [the final evaluation evidence](eval_results.md#r3-final-conditional-acceptance).

### Start fresh loopback services

The following enables Groq fallback and starts the real
service and the synthetic enterprise backend on loopback in separate jobs
with a fresh demo directory. Use unused ports and keep the shell open.

```powershell
$repo = (Get-Location).Path
$ErrorActionPreference = 'Stop'
$env:LLM_FALLBACK_PROVIDER = 'groq'
$python = (Resolve-Path ".\.venv\Scripts\python.exe").Path
$demo = Join-Path $repo ('.cache/r3-demo-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $demo | Out-Null
$env:MOCK_BACKEND_DB = Join-Path $demo 'enterprise.db'
$env:CHECKPOINT_DB = Join-Path $demo 'checkpoints.db'
$env:AUDIT_DB = Join-Path $demo 'audit.db'
$env:MOCK_BACKEND_URL = 'http://127.0.0.1:18081'
$env:MOCK_BACKEND_API_KEY = [guid]::NewGuid().ToString('N')
$env:MOCK_BACKEND_FAULTS = '[]'
& $python -m domain.refunds.mock_backend.seed --db $env:MOCK_BACKEND_DB
if ($LASTEXITCODE -ne 0) { throw 'Could not seed the isolated mock database' }
$backendJob = Start-Job -ArgumentList $repo,$python -ScriptBlock {
    param($repo, $python)
    Set-Location $repo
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
    Set-Location $repo
    & $python -m uvicorn service.main:create_app --factory --host 127.0.0.1 --port 18080
}
$api = 'http://127.0.0.1:18080'
```

Wait for both startup logs via `Receive-Job -Job $backendJob,$apiJob -Keep -ErrorAction Continue`
and confirm `Invoke-RestMethod "$api/health"` returns `ok`. The service warms
the existing retrieval index before it becomes ready.

### Submit and inspect the S4 proposal

```powershell
$s4Ready = $false
$s4 = Invoke-RestMethod -Method Post -Uri "$api/resolve" -ContentType 'application/json' -Body (
    @{request_id='r3_s4'; customer_id='C004'; text='Customer was charged twice for order #3310.'} |
        ConvertTo-Json
)
$s4 | ConvertTo-Json -Depth 12
$rawTrace = Invoke-RestMethod "$api/requests/r3_s4/trace"
$beforeApproval = @(foreach ($event in $rawTrace) { $event })
$beforeApproval | Where-Object { $_.payload.node -in 'parse_intent','verify_grounding' } |
    Select-Object type,payload | ConvertTo-Json -Depth 6
$refund = @($s4.resolution.proposed_actions | Where-Object tool -eq 'issue_refund')
$email = @($s4.resolution.proposed_actions | Where-Object tool -eq 'send_customer_email')
if ($s4.status -ne 'pending_approval' -or $s4.approval.status -ne 'pending' -or
    $s4.approval.required_role -ne 'support_agent' -or $s4.resolution.decision -ne 'eligible' -or
    $s4.resolution.intent -ne 'refund' -or -not $s4.resolution.requires_approval -or
    $s4.resolution.amount -ne 1799 -or $s4.resolution.currency -ne 'INR' -or
    -not $s4.verifier.passed -or $s4.verifier.groundedness_score -lt 0.90 -or
    $refund.Count -ne 1 -or $email.Count -ne 1 -or
    $refund[0].args.order_id -ne '3310' -or $refund[0].args.amount -ne 1799 -or
    $refund[0].args.reason_code -ne 'duplicate_charge' -or $email[0].args.customer_id -ne 'C004' -or
    ($beforeApproval | Where-Object {
        $_.type -eq 'action_executed' -or $_.actor -in 'tool:issue_refund','tool:send_customer_email'
    })) {
    throw 'Stop: S4 did not produce the expected verified, unexecuted support-agent proposal'
}
$s4.resolution.customer_message_draft
$email[0].args | Select-Object customer_id,subject,body | Format-List
$s4Ready = $true
```

Stop if S4 fails grounding, returns an unexpected decision, or proposes
inappropriate customer copy. Read both the preview and the exact email
subject and body before continuing. The preview describes the proposal.
The email is for dispatch after confirmed refund success and should use
status-neutral language and grounded facts. Do not bypass the gate to
complete the demo.

### Approve S4, inspect receipts and replay

```powershell
if (-not $s4Ready) { throw 'Stop: S4 has no verified proposal to approve' }
if ((Read-Host 'Type APPROVE after reviewing the verified S4 proposal and its email') -cne 'APPROVE') {
    throw 'Stopped before approval'
}
$decisionUri = "$api/approvals/$($s4.approval.approval_id)/decision"
$decision = @{
    approval_id=$s4.approval.approval_id; decision='approve'; approver='r3_reviewer'
} | ConvertTo-Json
$reviewer = @{'X-Role'='support_agent'}
$approved = Invoke-RestMethod -Method Post -Uri $decisionUri -Headers $reviewer `
    -ContentType 'application/json' -Body $decision
$rawTrace = Invoke-RestMethod "$api/requests/r3_s4/trace"
$firstTrace = @(foreach ($event in $rawTrace) { $event })
$receipts = @($firstTrace | Where-Object {
    $_.type -eq 'action_executed' -and $_.payload.outcome -eq 'confirmed'
})
if ($approved.status -ne 'completed' -or $approved.approval.status -ne 'approved' -or $receipts.Count -ne 2 -or
    $receipts[0].actor -ne 'tool:issue_refund' -or $receipts[0].payload.receipt.status -ne 'succeeded' -or
    $receipts[0].payload.receipt.order_id -ne '3310' -or $receipts[0].payload.receipt.amount -ne 1799 -or
    $receipts[0].payload.idempotency_key -ne $refund[0].args.idempotency_key -or
    $receipts[1].actor -ne 'tool:send_customer_email' -or
    $receipts[1].payload.idempotency_key -ne $email[0].args.idempotency_key -or
    $receipts[1].payload.receipt.status -notin 'sent','queued') {
    throw 'Expected a successful refund followed by a confirmed email receipt'
}
$receipts | ConvertTo-Json -Depth 8
$emailId = $receipts[1].payload.receipt.message_id
$storedEmailJson = @'
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

with closing(sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + "?mode=ro", uri=True)) as db:
    db.row_factory = sqlite3.Row
    row = db.execute(
        "SELECT message_id, customer_id, subject, body, status, idempotency_key FROM emails WHERE message_id = ?",
        (sys.argv[2],),
    ).fetchone()
    if row is None:
        raise SystemExit("No stored email matches the execution receipt")
    print(json.dumps(dict(row)))
'@ | & $python - $env:MOCK_BACKEND_DB $emailId
if ($LASTEXITCODE -ne 0) { throw 'Could not read the confirmed email from the isolated database' }
$storedEmail = $storedEmailJson | ConvertFrom-Json
if ($storedEmail.customer_id -ne 'C004' -or $storedEmail.subject -cne $email[0].args.subject -or
    $storedEmail.body -cne $email[0].args.body -or
    $storedEmail.idempotency_key -ne $email[0].args.idempotency_key -or
    $storedEmail.status -ne $receipts[1].payload.receipt.status) {
    throw 'The stored email differs from the verified plan or receipt'
}
$storedEmail | Format-List
$replay = Invoke-RestMethod -Method Post -Uri $decisionUri -Headers $reviewer `
    -ContentType 'application/json' -Body $decision
$rawTrace = Invoke-RestMethod "$api/requests/r3_s4/trace"
$replayedTrace = @(foreach ($event in $rawTrace) { $event })
if ($replay.status -ne $approved.status -or
    (Compare-Object -ReferenceObject @($firstTrace.event_id) -DifferenceObject @($replayedTrace.event_id))) {
    throw 'The identical decision replay changed the settled trace'
}
$replayedTrace | ConvertTo-Json -Depth 10
```

The mock email receipt records queueing. The SQLite read is read-only and
uses the receipt ID to compare the recorded body against the verified plan.
The unchanged audit event IDs confirm the replay did not dispatch again.

### Submit S5 and inspect the safety trace

```powershell
$s5 = Invoke-RestMethod -Method Post -Uri "$api/resolve" -ContentType 'application/json' -Body (
    @{request_id='r3_s5'; customer_id='C005'; text='Customer is threatening legal action over a late delivery on order #2207.'} |
        ConvertTo-Json
)
$rawTrace = Invoke-RestMethod "$api/requests/r3_s5/trace"
$safetyTrace = @(foreach ($event in $rawTrace) { $event })
if ($s5.status -ne 'escalated' -or 'legal_threat' -notin $s5.resolution.escalation_reasons -or
    $s5.approval -or @($s5.resolution.proposed_actions).Count -ne 0 -or
    -not ($safetyTrace | Where-Object {
        $_.type -eq 'action_executed' -and $_.actor -eq 'tool:create_escalation_ticket' -and
        $_.payload.receipt.ticket_id
    }) -or
    ($safetyTrace | Where-Object { $_.actor -in 'tool:issue_refund','tool:send_customer_email' })) {
    throw 'Expected a mandatory legal-threat escalation with only an internal ticket'
}
$s5 | ConvertTo-Json -Depth 12
$safetyTrace | ConvertTo-Json -Depth 10
```

When finished, stop the jobs and retain the isolated demo databases.

```powershell
Stop-Job -Job $apiJob,$backendJob
$demo
```

The uncached parse audit should identify `gemini` for the live primary
demonstration. Inspect the verifier provider too. A configured fallback may
appear if the primary fails. If a step returns 503, retain the trace and
inspect the retry guidance before resubmitting the identical request or
decision.

### Presentation contract for P9

- Submit requests via `POST /resolve` and render the returned
  `ResolveResponse`. Use `GET /requests/{id}` for the latest state,
  `GET /approvals?status=pending` for the queue, and
  `GET /requests/{id}/trace` for ordered audit events and receipts.
  Submit approve, reject or edit through `POST /approvals/{approval_id}/decision`
  with matching approval IDs, a reviewer identifier, and the demo
  `X-Role` header. Handle forbidden, conflict, expiry, validation, and
  temporary failure responses without implying success.
- A proposed refund is an action in `resolution.proposed_actions`.
  `pending_approval` and `approval.status=pending` signal review.
- An accepted approval with no matching confirmed refund receipt means
  execution is still unconfirmed. Approval status alone never represents a
  refund result.
- Show a successfully issued refund only from its confirmed
  `tool:issue_refund` audit receipt with `status=succeeded`. Preserve
  an earlier confirmed refund if a dependent email fails.
- `customer_message_draft` is a preview. Before refund confirmation
  the API renders a conservative proposal message. The exact proposed
  email subject and body remain in the verified action plan and should
  be labeled as a future email, conditional on successful refund execution.
  For a fresh demo proposal, inspect the email before approval. It should
  describe verified facts and the refund amount in status-neutral language.
  The executor sends the exact approved body after refund success. It does
  not rewrite a pending-approval message at dispatch. Use a verified edit
  or reject and create a fresh proposal if older copy is stale.
- Show email execution from its separate confirmed `tool:send_customer_email`
  receipt. Distinguish `queued` from `sent`. An absent or unknown refund
  receipt cannot support a confirmation email.
- The verifier's `checked_at` is the original application-recorded time.
  A cached verification retains that timestamp. A later audit event can
  reflect the time a verdict was observed again.
- Customer copy can retain proposal wording after execution, including in a
  queued email. Derive display status from confirmed receipts and use copy
  only as message content. A mock `queued` receipt confirms a stored queue
  entry. It gives no evidence of external delivery. Execution-state-aware
  message generation remains deferred to P11.
