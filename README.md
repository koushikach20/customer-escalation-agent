# Project 12 – Customer Escalation & Refund Resolver

## Data and golden set (items 6 and 7)

```bash
pip install pydantic pytest
python -m domain.refunds.mock_backend.seed --db domain/refunds/mock_backend/mock.db   # seed the mock backend
python -m pytest -q                                                                  # contracts, data and policy tests
```

| Path | What it is |
|---|---|
| `domain/refunds/mock_backend/schema.sql` | SQLite schema of the simulated company systems |
| `domain/refunds/mock_backend/seed.py` | Deterministic seed (fixed date 2026-11-16, seed 42) with planted rows |
| `domain/refunds/mock_backend/repository.py` | Reads rows into the domain contracts for the mock API |
| `domain/refunds/policies/*.md` | 18 policy documents, one numbered clause per retrieval chunk |
| `domain/refunds/policy_loader.py` | Parses policy files into clauses with metadata |
| `domain/refunds/data/planted_scenarios.json` | 11 planted scenarios (S1 to S11) with expected outcomes |
| `domain/refunds/data/golden_set.json` | 47-case golden evaluation set (S1 to S11 plus G12 to G47) |
| `domain/refunds/golden.py` | Golden-set models, loader and a database precondition checker |
| `tools/build_golden_set.py` | Regenerates `golden_set.json` |

## Mock backend

With the project dependencies installed, start the API from the repo root. The
runner seeds `MOCK_BACKEND_DB` if the file is missing. It listens on port 8001.

```bash
export MOCK_BACKEND_API_KEY=local-mock-key
python -m domain.refunds.mock_backend.run
```

Run these examples in a second shell with the same mock key. Each write requires
an `Idempotency-Key` header. Repeat a write with the same key to retrieve its
original receipt. Keys are scoped to each write endpoint.

```bash
api=http://localhost:8001
auth="X-API-Key: local-mock-key"
curl -H "$auth" "$api/orders/4821"
curl -H "$auth" "$api/shipments/4821"
curl -H "$auth" "$api/payments?order_id=4821"
curl -H "$auth" "$api/customers/C001/refunds"

curl -H "$auth" -H 'Idempotency-Key: demo-refund-1' \
  -H 'Content-Type: application/json' -d '{"order_id":"4821","amount":100,"reason_code":"damaged"}' \
  "$api/refunds"
curl -H "$auth" -H 'Idempotency-Key: demo-email-1' \
  -H 'Content-Type: application/json' -d '{"customer_id":"C001","subject":"Refund","body":"Your refund was issued."}' \
  "$api/emails"
curl -H "$auth" -H 'Idempotency-Key: demo-ticket-1' \
  -H 'Content-Type: application/json' -d '{"request_id":"demo-1","summary":"Review escalation","reasons":["legal_threat"],"priority":"normal"}' \
  "$api/tickets"

curl -H "$auth" -H 'Content-Type: application/json' \
  -d '{"target":"orders","mode":"unavailable","count":1}' "$api/admin/faults"
curl -H "$auth" "$api/orders/4821"
curl -X DELETE -H "$auth" "$api/admin/faults"
```

Fault targets are `orders`, `shipments`, `payments`, `refund_history`,
`refunds`, `emails`, and `tickets`. Modes are `timeout`, `unavailable`,
`error500`, and `off`. Omit `count` to keep a fault active until you turn
it off or clear all faults. The timeout fault waits longer than
`MOCK_BACKEND_CLIENT_TIMEOUT` seconds before returning HTTP 504.

For Compose, set startup faults as a JSON array in the service environment.

```yaml
environment:
  MOCK_BACKEND_FAULTS: '[{"target":"shipments","mode":"unavailable","count":1}]'
```

## Approval API

Build the policy index with `python -m domain.refunds.retrieval build`, start the seeded mock backend, then run `python -m uvicorn service.main:create_app --factory --port 8000`. See [API setup, endpoints, and offline tests](docs/api.md).
