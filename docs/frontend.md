# P9.1 frontend foundation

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

Use a browser-local index of IDs for P9.4, scoped to the configured API and labeled Local workspace history. Refresh records by ID and omit request text from the index. If global reporting becomes essential, seek approval for a paginated request summary endpoint first. Expose policy text or additional enterprise details only if the fields are essential and a scoped backend contract is approved.

## Architecture and local startup

`frontend/` contains the Vite and Tailwind configuration, strict TypeScript, React Router routes, a TanStack Query provider, typed FastAPI models and transport, shared UI components, and Vitest/Testing Library tests. Recharts is deferred until supported data warrants charts.

From the repository root in PowerShell, start the mock backend and FastAPI separately as documented in [API setup](api.md). Then in a separate terminal run:

```powershell
Set-Location .\frontend
npm.cmd ci
npm.cmd run dev
```

Open the URL printed by Vite. The default browser base is `/api`, proxied to `http://127.0.0.1:8000`. For the isolated R3 service, set `$env:API_PROXY_TARGET = 'http://127.0.0.1:18080'` before starting Vite. The frontend can open with FastAPI stopped and will show API unavailable. Health alone is connected to a page in P9.1. It polls every 30 seconds with a five-second timeout. Production hosting needs an SPA fallback and routing for the API prefix, or a configured `VITE_API_BASE_URL` and FastAPI CORS.

## Remaining checkpoints

1. **P9.2** Submit S4 and S5 with a client-generated stable request ID. Show a single processing state until the response returns. Recover by ID on ambiguity. Render structured intent, confidence, citations and available tool evidence. Render the actual grounding verdict and original checked_at, or explain when the verifier was inapplicable or its result unavailable. Distinguish hard rules, ungrounded output and tool failure.
2. **P9.3** Connect the approval queue and confirmation flows. Preserve server expiry and role rules, and expose supported edits only. Use matching confirmed refund and email receipts independently. A later email error preserves a confirmed refund. Label drafts as previews and proposed email as conditional. Record mock queueing separately from sending. Verify S4 through approval, both receipts and replay, and verify S5 through the internal ticket with no approval or external action.
3. **P9.4** Extend the per-request trace view into an audit explorer, add browser-local history and scenario entry points, and keep the dashboard limited to supported data. S4 and S5 have historical conditional acceptance. S1 remains live-variable and its final saved R3 regression failed.
4. **P9.5** Test receipt matching, partial execution, expired approvals and recovery offline, then inspect responsive layouts, keyboard interaction and the production build. Run the S4/S5 end-to-end demonstrations in an isolated synthetic environment. P9.2 and P9.3 can share a vertical implementation with separate tests for proposal and execution. P9.4 and P9.5 can overlap after the safety flows pass; dashboard work follows the S4/S5 demonstrations.
