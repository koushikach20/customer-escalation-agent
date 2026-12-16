# Project 12 – Customer Escalation & Refund Resolver

[Reviewer evidence and screenshots](docs/evidence/README.md) | [Fresh-clone Docker guide](docs/deployment.md) | [Official 47-case benchmark (FAIL)](docs/evidence/official-benchmark.md)

## Docker Compose evaluator startup

On Windows with Docker Desktop running Linux containers, copy `.env.example` to `.env.compose` if it does not exist, then set a
local `MOCK_BACKEND_API_KEY` plus the enabled providers' model names and credentials. Then run:

```powershell
docker compose --env-file .env.compose up --build -d --wait --wait-timeout 900
```

Open http://127.0.0.1:8080. The first startup downloads the embedding model and builds the Linux policy index.
P10 local container acceptance passed on December 15, 2026. It verified image builds, service
health, SPA route responses, API proxy behavior, and SQLite persistence after recreation. Full
live workflow execution inside Docker and remote GitHub Actions execution remain unverified.
See the [acceptance record and deployment commands](docs/deployment.md#p10-local-container-acceptance).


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

R3 recommends Gemini 3.5 Flash-Lite as primary and Groq GPT-OSS 120B as
fallback. Supply the enabled providers' existing keys privately. Use only
synthetic data with the Gemini free tier.

```dotenv
LLM_PRIMARY_PROVIDER=gemini
LLM_FALLBACK_PROVIDER=groq
GEMINI_MODEL=gemini-3.5-flash-lite
GROQ_MODEL=openai/gpt-oss-120b
GROQ_RESPONSE_FORMAT=auto
```

Set `LLM_FALLBACK_PROVIDER=none` for an isolated provider evaluation. Groq can
also run as the primary, and Gemini 3.8 Flash remains a configurable
alternative. Check model access and active limits before live testing.
[Groq models](https://console.groq.com/docs/models)
[Groq rate limits](https://console.groq.com/docs/rate-limits)
[Google AI Studio limits](https://aistudio.google.com/rate-limit)

The router retries primary timeouts, connection failures and provider
unavailability at most twice with short backoff. It skips same-provider retries
for authentication, permission, invalid requests, unsupported formats, unknown
failures and 429s. The enabled fallback gets one routing attempt. Structured
output can get a separate bounded repair. Groq defaults to `GROQ_RESPONSE_FORMAT=json_object`
and always validates locally with Pydantic. Use `auto` for full live evaluation.
It selects native strict `json_schema` for `ParsedIntent` and JSON Object Mode
for `DraftResolution` and `VerifierReport` before any HTTP request. Explicit
`json_schema` rejects unsupported schemas before dispatch. Repairs retain the
selected format. A provider failure never triggers a format downgrade.
Telemetry reports the selected format and cache entries are shared only when
the actual format and schema match.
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

Follow the [S4/S5 FastAPI acceptance commands](docs/api.md#r3-live-acceptance)
for the isolated approval and escalation demonstration. The
[R3 evaluation notes](docs/eval_results.md#r3-final-conditional-acceptance)
record the completed fallback experiments and the remaining live-quality limits.
