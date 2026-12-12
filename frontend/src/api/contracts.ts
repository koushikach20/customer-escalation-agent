// Mirrors service/main.py, core/contracts.py and domain/refunds/contracts.py.
export type Fields = Record<string, unknown>
export type DemoRole = 'support_agent' | 'manager'
export type ApprovalStatus = 'pending' | 'approved' | 'rejected' | 'edited' | 'expired'
export type ResolveStatus = 'pending_approval' | 'completed' | 'escalated' | 'failed'
export type EscalationReason = 'legal_threat' | 'fraud_suspected' | 'repeat_refunder'
  | 'low_confidence' | 'policy_silent' | 'ungrounded_output' | 'tool_failure'
  | 'step_limit' | 'injection_suspected' | 'amount_above_limit'

export interface ResolveRequest {
  text: string
  request_id?: string
  customer_id?: string | null
  submitted_by?: string
}

export interface ApprovalRequest {
  approval_id: string
  request_id: string
  tool: string
  args: Fields
  risk_summary: string
  required_role: string
  status: ApprovalStatus
  created_at: string
  expires_at?: string | null
}

type DecisionIdentity = { approval_id: string; approver: string; comment?: string | null }
type EditedArgs = { amount: number; customer_message?: string } | { amount?: number; customer_message: string }
export type ApprovalDecision = DecisionIdentity & (
  | { decision: 'approve' | 'reject'; edited_args?: null }
  | { decision: 'edit'; edited_args: EditedArgs }
)

export interface PolicyCitation {
  doc_id: string
  section: string
  chunk_id: string
  version?: string | null
}

export interface Resolution {
  request_id: string
  intent: 'refund' | 'replacement' | 'escalation' | 'info'
  decision: 'eligible' | 'not_eligible' | 'needs_info' | 'escalate'
  amount?: number | null
  currency: string
  reasoning: string
  policy_citations: PolicyCitation[]
  tool_evidence: { tool: string; call_id: string }[]
  confidence: number
  requires_approval: boolean
  escalation_reasons: EscalationReason[]
  missing_info: string[]
  proposed_actions: { tool: 'issue_refund' | 'send_customer_email' | 'create_escalation_ticket'; args: Fields }[]
  customer_message_draft?: string | null
}

export interface VerifierReport {
  passed: boolean
  groundedness_score: number
  unsupported_claims: string[]
  checked_at: string
}

export interface ResolveResponse {
  request_id: string
  status: ResolveStatus
  resolution?: Resolution | null
  approval?: ApprovalRequest | null
  verifier?: VerifierReport | null
  error?: string | null
}

export interface AuditEvent {
  event_id: string
  request_id: string
  ts: string
  type: 'request_received' | 'intent_parsed' | 'policy_retrieved' | 'tool_called'
    | 'tool_failed' | 'verifier_result' | 'approval_requested' | 'approval_decided'
    | 'action_executed' | 'escalated' | 'response_returned'
  actor: string
  payload: Fields
}

export interface RefundReceipt {
  refund_id: string
  order_id: string
  amount: number
  status: 'succeeded' | 'failed'
  idempotency_key: string
  issued_at: string
}
export interface EmailReceipt { message_id: string; status: 'queued' | 'sent' | 'failed' }
export interface TicketReceipt { ticket_id: string; status: 'open' }
export interface HealthResponse { status: 'ok' }
