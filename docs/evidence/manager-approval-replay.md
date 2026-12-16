# S1 | Manager approval and replay

**Recorded service demonstration, 15 December 2026, 17:59:37–18:03:05 UTC.** The customer reported damaged wireless earbuds and requested a refund for synthetic order 4821. A manager authorized one mock refund of INR 2,499. No money moved. One email entered the synthetic queue. Delivery was never confirmed.

## Why the proposal required review

The retained order was placed on 30 October 2026 and marked delivered. The shipment recorded delivery on 4 November at 10:00 UTC and status `damage_reported`. The placement date selected refund policy v3. The proposal cited refund-policy-v3 §§2.1 and 4.2, damaged-goods-sop §1.3 and electronics-policy §1.1. Verification scored 1.00 with zero unsupported claims. The required role was manager.

## What happened in order

| Audit events | Observation |
|---|---|
| 1–2 | Complaint received and intent parsed. |
| 3–9 | Five evidence reads, policy retrieval and mandatory risk check. |
| 10–12 | Verification passed. The workflow requested manager approval and returned pending. Zero refund or email writes. |
| 13 | Support-agent submission blocked at 18:01:49 UTC with HTTP 403. The proposal stayed pending. |
| 14 | Manager approved without edits at 18:03:05 UTC. |
| 15–17 | One mock refund confirmed successful at 18:03:05.230284 UTC. |
| 18–20 | Dependent email preparation began at 18:03:05.241698 UTC, after refund confirmation. One message queued. |
| 21 | Request completed. |

The role came from the demonstration's simulated reviewer header. The retained operator record identifies the support role. The blocked audit event records the refusal and HTTP status without storing the submitted role header. This demonstrates authorization checks under simulated identity.

### Exact approved email

**Subject** — Refund information

> Thank you for contacting us. This refund relates to your damaged item.

## Receipt and replay comparison

| Evidence | Pending and after refusal | Approved | Identical decision replay |
|---|---|---|---|
| Mock refund rows for this order | 0 | 1 succeeded, INR 2,499 | Same receipt, 1 row |
| Email rows | 0 | 1 queued | Same message, 1 row |
| Request | Pending | Completed | Completed |
| Audit events | 12 then 13 | 21 | 21 unchanged |

The approved and replay response, ordered trace and selected database row snapshots matched byte for byte in all three comparisons. No duplicate execution occurred in this settled replay. See the [manager demonstration record](../manager_demo.md) for the original procedure. The private snapshots and databases are unnecessary for startup.
