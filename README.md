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

## LLM providers

The service, real evaluation and smoke tool use the same provider configuration.
Set `LLM_PRIMARY_PROVIDER` to `gemini` or `groq`. Set
`LLM_FALLBACK_PROVIDER` to the other provider or `none`. The defaults are
`gemini` and `groq`. Only enabled providers need an API key and model ID.

For Groq-only development, set these values in your local `.env` and supply
`GROQ_API_KEY` privately.

```dotenv
LLM_PRIMARY_PROVIDER=groq
LLM_FALLBACK_PROVIDER=none
GROQ_MODEL=openai/gpt-oss-120b
```

To add Gemini as fallback, set `LLM_FALLBACK_PROVIDER=gemini` and supply
`GEMINI_API_KEY` and your existing `GEMINI_MODEL`. Check model access and
active limits for your project before live testing.
[Groq models](https://console.groq.com/docs/models)
[Groq rate limits](https://console.groq.com/docs/rate-limits)
[Google AI Studio limits](https://aistudio.google.com/rate-limit)

The router retries primary timeouts, connection failures and provider
unavailability at most twice with short backoff. It skips same-provider retries
for authentication, permission, invalid requests, unsupported formats, unknown
failures and 429s. The enabled fallback gets one routing attempt. Structured
output can get a separate bounded repair. Groq uses JSON object mode and
local Pydantic validation. Strict native JSON Schema requires all object
properties to be listed as required and `additionalProperties: false` on
every object. The existing schemas include defaulted properties outside their
required lists, such as `ParsedIntent.order_id` and `VerifierReport.checked_at`.
[Groq structured outputs](https://console.groq.com/docs/structured-outputs)

A service 429 can route to fallback. The router skips a rate-limited provider
during its reported cooldown without sleeping for the reset. If timing is
unavailable, it applies a one-second cooldown. Evaluation and smoke stop
at the first 429 and never retry exhausted quota automatically.

Run a targeted live check after configuring the selected model and key.

```powershell
python -m tools.smoke_llm --live --provider groq --cases S1 --max-llm-calls 2 --no-cache
python -m tools.smoke_llm --live --provider gemini --cases S1 --max-llm-calls 2 --no-cache
```

Select a small real evaluation batch with `--cases` and an explicit
`--max-llm-calls`, then use the report's resume IDs after checking your
quota. The shared cap counts actual dispatches across providers, including
retries, schema repairs, fallbacks, judges, redrafts and 429s. A cache hit
or a locally blocked request uses zero slots. A single generation can exceed
the remaining provider token allowance even with HTTP slots available. Compare
reported token usage and remaining-token headers with the account's current
limits before resuming. The provider may omit usage or quota metadata.
Use a two-provider configuration for G47, which evaluates recovery from a
primary outage through the fallback.

Cache entries retain provider and model provenance, and cache hits are labeled
in diagnostics. `--no-cache` skips reads and writes for the smoke run. Safe
attempt metadata is available in the evaluation JSON and at INFO on the
`core.llm.base` logger. It includes attempt ID, routing, stage, latency,
HTTP status, validation outcome, usage when reported, and allowlisted quota
metadata. Provider availability, account limits and live decision quality
require manual verification.
