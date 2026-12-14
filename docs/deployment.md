# Deployment and packaging

## Services and prerequisites

Use Docker Desktop with the Linux engine and Docker Compose v2 on Windows. Run the commands below in
PowerShell from the repository root. Confirm the server section of `docker version` works and check
`docker compose version`. Native development remains available through the README.

- **frontend** serves the lockfile-built React bundle through Nginx and publishes only a loopback
  port, 8080 by default. Direct SPA links return the app shell. Nginx strips the `/api` prefix,
  forwards request bodies and headers, preserves backend statuses, and never retries an upstream
  request. Its upstream inactivity timeout is 300 seconds.
- **api** runs the existing FastAPI factory with one Uvicorn worker and explicit lifespan handling.
  It can reach the enterprise service by DNS, and enabled providers over outbound HTTPS.
- **enterprise** serves the existing authenticated mock API. Health requires an authenticated
  SQLite-backed order read. It publishes no host port.
- **prepare-retrieval** populates and validates Linux retrieval assets, then exits successfully. The
  API waits for this job and healthy enterprise, and the frontend waits for API health. The API
  listens only after its application lifespan startup succeeds. The enterprise service shares an isolated internal
  network with FastAPI. The frontend, API and preparation job use the default project network,
  which permits outbound access for asset downloads and provider calls.

The backend image is shared by all three Python services and runs as UID 10001 with writable
named volumes. Docker copies the image's writable state subdirectories into fresh volumes.
[Docker named-volume initialization](https://docs.docker.com/engine/storage/volumes/).
The image uses the existing Python pins and a separately pinned CPU Torch wheel.
Image build and first model preparation require network access. Linux image size, peak memory
and startup time remain unmeasured.

## First startup in PowerShell

Use a separate ignored configuration file. Compose loads it for interpolation, and only explicitly
listed settings enter each container. Existing PowerShell environment variables take precedence.
Remove conflicting shell overrides before starting if you want the file's values. Compose
intentionally sets container storage paths and the internal mock URL.

```powershell
docker version
docker compose version
if (-not (Test-Path .env.compose)) { Copy-Item .env.example .env.compose }
notepad .env.compose
```

Set a unique local `MOCK_BACKEND_API_KEY`, plus the keys for the enabled LLM providers. For the
recommended demo, set `GEMINI_MODEL=gemini-3.5-flash-lite`, `GROQ_MODEL=openai/gpt-oss-120b`
and `GROQ_RESPONSE_FORMAT=auto`. Keep `LLM_PRIMARY_PROVIDER=gemini` and
`LLM_FALLBACK_PROVIDER=groq`. Set the fallback to `none` if enabling only the primary. Use
`APP_PORT` to choose a different free loopback port. Keep both provider keys private. Never put
them in frontend environment variables or share rendered Compose configuration. Use `config --quiet`
to validate. The frontend receives no runtime secrets, and neither image copies dotenv files.

```powershell
docker compose --env-file .env.compose config --quiet
docker compose --env-file .env.compose up --build -d --wait --wait-timeout 900
docker compose --env-file .env.compose ps -a
Invoke-RestMethod http://127.0.0.1:8080/api/health
Start-Process http://127.0.0.1:8080
```

Expect the retrieval service to exit with code 0 and the other services to become healthy.
The first retrieval run downloads the configured MiniLM model to the Hugging Face cache, builds
Chroma from the bundled policies, and verifies a dense query. BM25 is rebuilt from the corpus in
memory when each retriever opens. The image does not copy the Windows Chroma directory or assume
that its generated assets are portable. Reuse validates the expected collection, policy count and
a query. To prepare assets before configuring providers, run:

```powershell
docker compose --env-file .env.compose build prepare-retrieval
docker compose --env-file .env.compose run --rm --no-deps prepare-retrieval
```

If preparation was interrupted or fails validation, inspect its logs. For an isolated
demo, remove the retrieval volume only after stopping Compose and checking the project/volume name.
Then rerun startup to build clean retrieval assets while preserving both database volumes.

## Warm operation and recovery

Set `PREPARE_HF_HUB_OFFLINE=1` in `.env.compose` after preparation if
you want later initialization runs to use cached assets exclusively. API retrieval always starts
in Hugging Face offline mode. Cached model and index startup still loads Python and ML libraries,
opens Chroma, reconstructs BM25 and warms a query. The application's existing warmup timer starts
after the ML import. The earlier Windows offline diagnosis recorded 151.085 seconds for that import
and 5.025 seconds for warm-up after import. Those figures are native measurements. The Compose probe allows a three-minute startup grace period before counting
failures. Diagnose preparation versus lifespan failures from their respective logs before changing
any timeout.

```powershell
docker compose --env-file .env.compose logs --tail 100 prepare-retrieval enterprise api frontend
docker compose --env-file .env.compose restart enterprise api frontend
docker compose --env-file .env.compose up -d --wait --wait-timeout 600
docker compose --env-file .env.compose stop
docker compose --env-file .env.compose down
```

The `enterprise` volume contains mock SQLite data and durable idempotency records. The `api`
volume contains checkpoints, the request/approval table, transition lock database, audit database
and LLM cache. The `retrieval` volume contains Chroma and the Hugging Face cache. Compose restart,
stop and ordinary down preserve these volumes. Stop services before copying database directories
for backup and preserve any SQLite sidecars with their databases. Seed initialization publishes a
validated fresh database atomically. Existing databases are checked in place and keep SQLite's normal journal recovery. Startup
never replaces an existing database.

The workflow takes a SQLite `BEGIN IMMEDIATE` lock in a separate lock database across state
transitions. A competing transition waits for up to five seconds and can return HTTP 503 with
`Retry-After: 1`; the earlier intermittent responses could result from exceeding that bound,
but their precise cause was never captured. Audit unavailability can also yield 503.
Keep one worker and local volumes, avoid duplicate concurrent submissions, and check persisted
request status before making a deliberate retry. Proxy retries are disabled. Lock boundaries,
idempotency behavior and business logic are unchanged.

### Destructive reset for an isolated demo

Verify the Compose project name and volume list first. The following deletes all three named
volumes for the specified project, including enterprise data, approvals, audit and retrieval
assets. Use it only for the disposable acceptance project from the next section.

```powershell
docker volume ls --filter label=com.docker.compose.project=p10accept
docker compose --env-file .env.compose -p p10accept down --volumes
```

## Manual P10 container acceptance

Choose an unused `APP_PORT` and a fresh project name if `p10accept` has been used before.
Startup and these read-only HTTP checks make no LLM requests. The real app factory requires
configured credentials for enabled providers even for startup. The existing offline tests use
dependency injection, which the production container entrypoint does not expose. Full offline
workflow execution is covered by pytest, and is outside this packaged smoke check.

```powershell
$compose = @('--env-file', '.env.compose', '-p', 'p10accept')
$base = 'http://127.0.0.1:8080' # Change to the selected APP_PORT if different.
docker compose @compose config --quiet
docker compose @compose build
docker compose @compose up -d --wait --wait-timeout 900
docker compose @compose ps -a
docker compose @compose logs --tail 80 prepare-retrieval api
foreach ($route in '/', '/requests/id/p10-probe', '/audit') {
    if ((Invoke-WebRequest -UseBasicParsing "$base$route").StatusCode -ne 200) { throw "SPA failed at $route" }
}
if ((Invoke-RestMethod "$base/api/health").status -ne 'ok') { throw 'API health failed' }
# Expect 404 with {"detail":"Unknown request"} from FastAPI.
curl.exe -i "$base/api/requests/p10-probe"
# Check an authenticated read from the API container across the Compose network.
$order = @'
import os, sqlite3
with sqlite3.connect(os.environ["MOCK_BACKEND_DB"]) as db:
    print(db.execute("SELECT order_id FROM orders LIMIT 1").fetchone()[0])
'@ | docker compose @compose exec -T enterprise python -
@'
import os, sys
from urllib.parse import quote
from urllib.request import Request, urlopen
url = os.environ["MOCK_BACKEND_URL"] + "/orders/" + quote(sys.argv[1], safe="")
request = Request(url, headers={"X-API-Key": os.environ["MOCK_BACKEND_API_KEY"]})
with urlopen(request, timeout=5) as response:
    assert response.status == 200
    print("Enterprise read OK")
'@ | docker compose @compose exec -T api python - $order
```

For a durable storage check, add a probe table only to the fresh acceptance databases, then
recreate the containers with retrieval verification offline. The table and value must survive in
all three databases. This tests mounted storage without inserting business records or calling
the providers. The offline regression suite separately covers workflow and approval recovery.

```powershell
$write = @'
import os, sqlite3, sys
for name in sys.argv[1:]:
    with sqlite3.connect(os.environ[name]) as db:
        db.execute("CREATE TABLE IF NOT EXISTS p10_probe (value TEXT PRIMARY KEY)")
        db.execute("INSERT OR IGNORE INTO p10_probe VALUES ('retained')")
'@
$check = @'
import os, sqlite3, sys
for name in sys.argv[1:]:
    with sqlite3.connect(os.environ[name]) as db:
        assert db.execute("SELECT value FROM p10_probe").fetchall() == [("retained",)], name
        print(name, "retained")
'@
$write | docker compose @compose exec -T enterprise python - MOCK_BACKEND_DB
$write | docker compose @compose exec -T api python - CHECKPOINT_DB AUDIT_DB
docker compose @compose down
$priorOffline = $env:PREPARE_HF_HUB_OFFLINE
try {
    $env:PREPARE_HF_HUB_OFFLINE = '1'
    docker compose @compose up -d --wait --wait-timeout 600
    if ($LASTEXITCODE -ne 0) { throw 'Offline warm startup failed' }
} finally {
    $env:PREPARE_HF_HUB_OFFLINE = $priorOffline
}
$check | docker compose @compose exec -T enterprise python - MOCK_BACKEND_DB
$check | docker compose @compose exec -T api python - CHECKPOINT_DB AUDIT_DB
Invoke-RestMethod "$base/api/health"
docker compose @compose down
```

If a service is unhealthy, run `ps -a` and inspect that service's logs. For a preparation failure,
check network access on the first run, offline mode on a warm run and free Docker disk space.
For an API startup failure, check provider configuration, retrieval logs and volume permissions.
If the host port is busy, select another `APP_PORT`. Run these commands only against isolated
named volumes and retain the existing Windows demonstration databases and evidence.

## CI and later checkpoints

The GitHub Actions workflow runs on push and pull request. The backend job installs CPU
dependencies, runs Ruff and offline pytest, then validates Compose configuration. The frontend
job uses npm ci, typecheck, ESLint, Vitest in non-watch mode and Vite production build. Both jobs
cache downloaded dependencies. Images and integrated startup are checked through the manual
procedure above. Neither job needs provider credentials.

P11 owns the deferred evaluation work. Before P12 exposes any service publicly, review
authentication and authorization, TLS, secret injection, backup and restore, resource measurements,
and SQLite concurrency limits. The current local demo authorization and loopback port are meant
for evaluation.
