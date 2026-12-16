# Deployment and packaging

## Final submission

Use local Docker Compose from a clean checkout. No public cloud deployment or historical databases are required. See the [reviewer evidence](evidence/README.md) and [final Docker measurements](evidence/docker-acceptance.md). The earlier P10 record below documents restart persistence separately.

Use synthetic complaints only. The role selector sends a simulated identity. Anyone with access could select manager, so keep the application on loopback. Refunds affect a mock ledger. Queued messages have no confirmed delivery. The page at [Evaluation](http://127.0.0.1:8080/evaluation) presents recorded evidence without running a benchmark.

For zero-payment use, obtain personal free-tier credentials from the enabled providers only if you have verified free quota and disabled paid access. The app has no billing cutoff. If free access is unavailable, use the repository evidence and skip live generation. A local mock-service key is a separate random secret you create yourself. Never paste credentials into tracked examples or frontend settings.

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
Image build and first model preparation require network access. See the [measured local resource profile](evidence/docker-acceptance.md).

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

## Windows build transfer errors

If BuildKit reports `invalid file request` for a Dockerfile or source file in a synchronized folder, first try a clean checkout in an ordinary local folder outside OneDrive. Use the same startup steps above. Do not copy an existing runtime directory into the checkout.

The fallback used at P12.3A was to stream ordinary file contents instead of Windows reparse metadata. The following equivalent commands use optional host Python 3.11 with its standard library. Run from the repository root after configuring the private environment file. The allowlist is specific to this frozen revision. The image tags match the shared backend and the Compose project named `resolverreview`. Use an unused project name and free port. Keep this project name for subsequent commands.

```powershell
@'
import io, pathlib, subprocess, tarfile
P = pathlib.Path
for base,tag,files,dirs in [
    (P('.'),'customer-escalation-backend:local',
     ['requirements.txt','requirements-cpu.txt','evaluation/__init__.py','evaluation/policy_worker.py','tools/container_startup.py'],
     ['core','agent','domain','service']),
    (P('frontend'),'resolverreview-frontend',
     ['package.json','package-lock.json','nginx.conf','index.html','vite.config.ts','tsconfig.json','postcss.config.js','tailwind.config.js'],['src'])]:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf,mode='w') as tar:
        paths = [base/name for name in ['Dockerfile','.dockerignore']+files]
        for folder in dirs:
            paths.extend(p for p in (base/folder).rglob('*') if p.is_file() and
                         not any(a.startswith('.') or a in ('__pycache__','node_modules','results') for a in p.parts) and
                         p.suffix.lower() in ('.py','.sql','.json','.md','.txt','.ts','.tsx','.css','.yaml','.yml','.csv'))
        for path in sorted(paths):
            data = path.read_bytes()
            entry = tarfile.TarInfo(path.relative_to(base).as_posix())
            entry.size = len(data)
            tar.addfile(entry,io.BytesIO(data))
    subprocess.run(['docker','build','--quiet','-t',tag,'-'],input=buf.getvalue(),check=True)
'@ | py -3.11 -
if ($LASTEXITCODE -ne 0) { throw 'Image build failed' }
docker compose --env-file .env.compose -p resolverreview up --no-build -d --wait --wait-timeout 900
docker compose --env-file .env.compose -p resolverreview ps -a
```

For this alternative, add `-p resolverreview` before the subcommand in all remaining Compose examples. A cold start needs network access for images, packages and model assets. If health checks fail, inspect `ps -a` and local service logs privately, verify the port, free disk space and the configured keys. A failed model download requires online preparation before offline startup.

## Warm operation and recovery

For the default project, shut down and restart with the same configuration. Ordinary down preserves the named volumes. Avoid volume removal or pruning. After startup check for a successful preparation exit, three healthy services, a JSON health result and the Evaluation page in the browser. Substitute your configured port if needed.

```powershell
docker compose --env-file .env.compose down
docker compose --env-file .env.compose up -d --no-build --wait --wait-timeout 900
docker compose --env-file .env.compose ps -a
Invoke-RestMethod http://127.0.0.1:8080/api/health
Start-Process http://127.0.0.1:8080/evaluation
```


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

### Historical reset example for a disposable demo

Skip this section for submission, acceptance and recording. Never reset retained evidence or a project you need to restart.

Verify the Compose project name and volume list first. The following deletes all three named
volumes for the specified project, including enterprise data, approvals, audit and retrieval
assets. Use it only for the disposable acceptance project from the next section.

```powershell
docker volume ls --filter label=com.docker.compose.project=p10accept
docker compose --env-file .env.compose -p p10accept down --volumes
```

## P10 local container acceptance

Manual acceptance passed on December 15, 2026, using the isolated Compose project `p10accept`.
The host ran Docker Desktop 4.44.2, Docker Client and Engine 28.3.2, and Docker Compose 2.39.1.
It used WSL 2 with a Linux amd64 engine in the `desktop-linux` context.

- **Build and startup.** The Docker images built successfully. `api`, `enterprise`, and `frontend`
  became healthy, and `prepare-retrieval` exited with code 0. Only the frontend published
  `127.0.0.1:8080`. `GET /api/health` through Nginx returned status `ok`.
- **SPA and proxy.** `GET /`, `GET /requests/id/p10-probe`, and `GET /audit` each returned
  HTTP 200. `GET /api/requests/p10-probe` returned HTTP 404 with content type `application/json`
  and body `{"detail":"Unknown request"}`. An authenticated enterprise order read from the API
  container returned HTTP 200 and printed `Enterprise read OK`.
- **Persistence and warm startup.** A `p10_probe` table with the value `retained` was written to
  each isolated database. Compose `down` removed containers and networks while preserving the
  named volumes. Compose `up` with `PREPARE_HF_HUB_OFFLINE=1` completed retrieval preparation,
  brought all three long-running services back to healthy, and returned `ok` through
  `/api/health` again. The probes confirmed `MOCK_BACKEND_DB retained`,
  `CHECKPOINT_DB retained`, and `AUDIT_DB retained`.

Compose reported warm recreation durations of 69.2 seconds for `prepare-retrieval`, 69.2 seconds
for `enterprise`, 68.3 seconds for `api`, and 75.4 seconds for `frontend`. These durations overlap
and cannot be used as independent service initialization timings or benchmark results.

The HTTP checks verified SPA route serving. The earlier native live browser acceptance is recorded
separately in the [frontend guide](frontend.md). The storage probes verified mounted SQLite
persistence, while the offline regression suite covers workflow and approval recovery. Offline
retrieval startup exercised cached model and index assets. Production containers do not expose
`FakeLLM` injection, and offline LLM generation and full live workflow execution inside Docker
remain unverified. No live resolution requests or provider calls were intentionally made during
this container acceptance.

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

## CI and historical P10 status

The GitHub Actions workflow runs on push and pull request. The backend job installs CPU
dependencies, runs Ruff and offline pytest, then validates Compose configuration. The frontend
job uses npm ci, typecheck, ESLint, Vitest in non-watch mode and Vite production build. Both jobs
cache downloaded dependencies, and neither job needs provider credentials. Remote GitHub Actions
execution remains unverified. At P10, 336 backend tests and 39 frontend tests had passed locally.
The [later verification record](frontend.md#p122-verification) covers 376 backend and 47 frontend tests.

P11 was pending at P10. The [completed evaluation](evidence/official-benchmark.md) records the subsequent FAIL verdict. The demo role header does not provide
production authentication. Public deployment requires appropriate authentication, authorization,
TLS, secret management, backup and restore, resource measurements, and deployment safeguards that
account for SQLite concurrency limits.
