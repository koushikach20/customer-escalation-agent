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
