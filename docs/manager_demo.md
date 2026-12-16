# S1 manager demonstration · completed

**PASS · December 15, 2026 · 17:59:37–18:03:05 UTC.** This separate live
service demonstration used synthetic data and simulated roles supplied by
the X-Role header. Production authentication was outside its scope. The mock
refund moved no money. The queued email has no delivery confirmation.

### Retained evidence

Local evidence directory
`.cache/p11-manager-af3a7446310240898ee7642ef1094f00/`.
The request and enterprise records identify `p11_s1`, customer C001 and
order 4821 for wireless earbuds. The October 30 order falls under refund
policy v3. The eligible INR 2,499 proposal cited refund-policy-v3 §2.1 and
§4.2, damaged-goods-sop §1.3 and electronics-policy §1.1.

| Audit events | Observed result |
| --- | --- |
| 1–9 | Request, intent, five evidence reads, policy retrieval and hard-rule check |
| 10–12 | Grounding 1.00, zero unsupported claims, manager approval `appr_p11_s1` requested, `pending_approval` returned |
| 13 | Support attempt blocked at 18:01:49 UTC. `support.txt` labels the HTTP 403. The audit event records the denial and status without the submitted role header. |
| 14 | Manager approved at 18:03:05 UTC with no edited fields. Both proposed actions retained their original arguments. |
| 15–17 | One mock refund attempt confirmed successful at 18:03:05.230284 UTC |
| 18–20 | Email preparation began at 18:03:05.241698 UTC, after refund confirmation. One message queued. |
| 21 | Final status `completed` |

The pending and forbidden responses matched. Both row snapshots were empty
for this order's refunds and all emails. Neither trace contained a customer
write. The approved receipts and enterprise rows identify exactly one of each.

- Mock refund `8b316d71-333a-4342-91ac-70d268f258c9` for INR 2,499.
- Queued message `b54b35b5-a7fb-4478-ae3f-c6348164c80f` to C001.
  Subject **Refund information**. Exact body follows.

> Thank you for contacting us. This refund relates to your damaged item.

The approved and replay response, trace and selected rows matched byte for
byte across all three JSON pairs. Replay added no events or duplicate writes.
Read-only SQLite inspection reconciled the durable decision, 21 audit events
and enterprise records with the saved evidence.

**Operator-reported shutdown.** Both jobs completed and no demonstration
listeners remained. The two retained stop files show shutdown was requested.
They cannot independently establish process exit or port release.

## Reproduction runbook

Use one dedicated Windows PowerShell session in the repository root. Paste
one block at a time. This is a live provider request with synthetic data.
Only the isolated mock backend records a refund and queues an email. No money
moves and no message is delivered. Demo roles are simulated via headers.
Use a private machine and loopback only. Keep credentials and terminal history
out of screenshots. Require the installed environment, cached embedding model,
frozen index, privately configured provider keys and available quota.

**Stop on any error or mismatch.** Keep the folder and proceed to shutdown.
Never resubmit, retry an uncertain decision or poll after a decision timeout.
Reading workflow state can resume previously accepted work. Examine preserved
evidence offline first. Run only one resolve, with normal provider retries,
fallback, schema repair and at most one grounding redraft. The API has no
evaluation CLI dispatch cap. Stop if this exposure exceeds available quota.

## 1. Isolate storage and start both servers

```powershell
$ErrorActionPreference = 'Stop'
$repo = (Get-Location).Path
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
$ports = 18190,18191,15190
function Get-DemoListeners {
    [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
        Where-Object { $_.Port -in $ports }
}
if (Get-DemoListeners) { throw 'Demo port in use' }
$env:CHROMA_DIR = (Resolve-Path .\.chroma).Path
if (!(Test-Path .\.chroma\chroma.sqlite3)) { throw 'Missing frozen index' }
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
$env:EMBEDDING_MODEL = 'sentence-transformers/all-MiniLM-L6-v2'
$env:LLM_PRIMARY_PROVIDER = 'gemini'
$env:GEMINI_MODEL = 'gemini-3.5-flash-lite'
$env:LLM_FALLBACK_PROVIDER = 'groq'
$env:GROQ_MODEL = 'openai/gpt-oss-120b'
$env:GROQ_RESPONSE_FORMAT = 'auto'
$env:LLM_CACHE = 'false'
$env:MOCK_BACKEND_FAULTS = '[]'
$env:MOCK_BACKEND_API_KEY = [guid]::NewGuid().ToString('N')
$env:MOCK_BACKEND_URL = 'http://127.0.0.1:18191'
$api = 'http://127.0.0.1:18190'
$demo = (New-Item -ItemType Directory -Path (Join-Path $repo ('.cache\p11-manager-' + [guid]::NewGuid().ToString('N')))).FullName
$demo
$env:MOCK_BACKEND_DB = Join-Path $demo enterprise.db
$env:CHECKPOINT_DB = Join-Path $demo checkpoint.db
$env:AUDIT_DB = Join-Path $demo audit.db
if (Test-Path $env:MOCK_BACKEND_DB) { throw 'Never reseed' }
& $python -m domain.refunds.mock_backend.seed --db $env:MOCK_BACKEND_DB
if ($LASTEXITCODE) { throw 'Seed failed' }
$serve = {
    param($repo,$python,$kind,$port,$demo)
    Set-Location -LiteralPath $repo
    @'
import sys, threading, time, uvicorn
from pathlib import Path
kind, port, folder = sys.argv[1:]
if kind == "backend":
    from core.config import Settings
    from domain.refunds.mock_backend.api import create_app
    settings = Settings.from_env()
    app = create_app(settings.mock_backend_db, settings)
else:
    from service.main import create_app
    app = create_app()
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=int(port), log_level="warning"))
def monitor():
    while not Path(folder, kind + ".stop").exists():
        time.sleep(.25)
    server.should_exit = True
threading.Thread(target=monitor, daemon=True).start()
server.run()
'@ | & $python - $kind $port $demo
    if ($LASTEXITCODE) { throw 'Server failed' }
}
$backend = Start-Job -ScriptBlock $serve -ArgumentList $repo,$python,'backend',18191,$demo
$resolver = Start-Job -ScriptBlock $serve -ArgumentList $repo,$python,'resolver',18190,$demo
function Wait-DemoEndpoint($job,$url,$headers) {
    for ($i=0; $i -lt 180; $i++) {
        if ($job.State -ne 'Running') { throw 'Server stopped' }
        try { return Invoke-RestMethod -Uri $url -Headers $headers -TimeoutSec 3 }
        catch { Start-Sleep -Seconds 2 }
    }
    throw 'Startup timeout'
}
$auth = @{'X-API-Key'=$env:MOCK_BACKEND_API_KEY}
$order = Wait-DemoEndpoint $backend "$env:MOCK_BACKEND_URL/orders/4821" $auth
$shipment = Invoke-RestMethod "$env:MOCK_BACKEND_URL/shipments/4821" -Headers $auth
$order,$shipment | ConvertTo-Json -Depth 12
if ((Wait-DemoEndpoint $resolver "$api/health" @{}).status -ne 'ok') { throw 'Not healthy' }
```

Require healthy status, 4821, C001, delivered wireless earbuds, INR 2,499.
Check delivery November 4, 2026 at 10:00 and damage reported with photo
November 5 at 11:00, 25 hours later. Use the dated event for the 48-hour
electronics rule. Service time is current UTC. The benchmark used a fixed
clock. Do not change dates to force eligibility.

## 2. Define evidence collection and checks

These helpers use raw responses and read-only SQLite queries. Each stage
retains its state, complete trace and selected enterprise rows locally.

```powershell
$req = "$api/requests/p11_s1"
$approvalId = 'appr_p11_s1'
$endpoint = "$api/approvals/$approvalId/decision"
$decision = @{approval_id=$approvalId; decision='approve'; approver='demo_reviewer'} | ConvertTo-Json -Compress
$post = @{UseBasicParsing=$true; Method='Post'; ContentType='application/json'; TimeoutSec=600}
$verify = @'
import json, sqlite3, sys
from pathlib import Path
if not __debug__:
    raise RuntimeError("Enable Python assertions")
root, stage = Path(sys.argv[1]), sys.argv[2]
def read(name):
    return json.loads((root / (name + ".json")).read_text(encoding="utf-8-sig"))
state, trace = read(stage), read(stage + "-trace")
pending = read("pending")
r, a, v = (pending[k] for k in ("resolution", "approval", "verifier"))
assert pending["status"] == "pending_approval" and a["status"] == "pending"
assert a["required_role"] == "manager" and a["approval_id"] == "appr_p11_s1"
assert r["intent"] == "refund" and r["decision"] == "eligible" and r["requires_approval"]
assert r["currency"] == "INR" and r["amount"] == 2499 and r["policy_citations"]
assert v["passed"] and v["groundedness_score"] >= .90 and not v["unsupported_claims"]
refund, mail = r["proposed_actions"]
assert refund["tool"] == a["tool"] == "issue_refund" and mail["tool"] == "send_customer_email"
f, m = refund["args"], mail["args"]
assert f == a["args"] and f["order_id"] == "4821" and f["amount"] == 2499 and f["reason_code"] == "damaged"
assert r["customer_message_draft"] == "A refund is proposed for INR 2,499.00. It requires approval."
assert m["customer_id"] == "C001" and m["subject"] == "Refund information"
assert m["body"] == "Thank you for contacting us. This refund relates to your damaged item."
db = sqlite3.connect((root / "enterprise.db").as_uri() + "?mode=ro", uri=True)
db.row_factory = sqlite3.Row
rows = {t: [dict(row) for row in db.execute(sql)] for t, sql in {
    "refunds": "SELECT refund_id,order_id,customer_id,amount,idempotency_key FROM refunds WHERE order_id='4821'",
    "emails": "SELECT message_id,customer_id,subject,body,status,idempotency_key FROM emails"
}.items()}
db.close()
(root / (stage + "-rows.json")).write_text(json.dumps(rows, indent=2), encoding="utf-8")
print(json.dumps(rows, indent=2))
def events(kind, outcome):
    return [(i,e) for i,e in enumerate(trace) if e["type"] == kind and e["payload"].get("outcome") == outcome]
blocked = events("approval_decided", "submission_blocked")
if stage != "pending":
    (denial,) = blocked
    assert denial[1]["payload"]["http_status"] == 403
if stage in ("pending", "forbidden"):
    assert state["status"] == "pending_approval" and state["approval"] == a and state["resolution"] == r
    assert not any(rows.values())
    assert not any(e["type"] == "action_executed" or e["actor"] in
                   ("tool:issue_refund", "tool:send_customer_email") for e in trace)
else:
    assert state["status"] == "completed" and state["approval"]["status"] == "approved"
    (accepted,) = events("approval_decided", "approved")
    assert accepted[1]["actor"] == "demo_reviewer" and accepted[1]["payload"]["role"] == "manager"
    assert denial[0] < accepted[0]
    done = events("action_executed", "confirmed")
    assert len(done) == sum(e["type"] == "action_executed" for e in trace) == 2
    previous = accepted[0]
    for (i,event), action, table, identity, status in zip(done, (refund,mail),
            ("refunds","emails"), ("refund_id","message_id"), ("succeeded","queued")):
        actor = "tool:" + action["tool"]
        key = action["args"]["idempotency_key"]
        calls = [(j,e) for j,e in events("tool_called","prepared") if e["actor"] == actor]
        assert calls and all(previous < j < i and e["payload"]["idempotency_key"] == key for j,e in calls)
        assert event["actor"] == actor and event["payload"]["idempotency_key"] == key
        receipt = event["payload"]["receipt"]
        print(receipt)
        row, = rows[table]
        assert receipt["status"] == status and receipt[identity] == row[identity]
        assert row["customer_id"] == "C001" and row["idempotency_key"] == key
        if table == "refunds":
            assert row["amount"] == receipt["amount"] == 2499 and receipt["order_id"] == "4821"
        else:
            assert row["status"] == "queued" and all(row[k] == value for k,value in m.items())
        previous = i
    if stage == "replay":
        assert state == read("approved") and trace == read("approved-trace") and rows == read("approved-rows")
print(stage, "checks passed")
'@
function Confirm-DemoStage([string]$stage) {
    Invoke-WebRequest -UseBasicParsing -Uri "$req/trace" -OutFile (Join-Path $demo "$stage-trace.json")
    $verify | & $python - $demo $stage
    if ($LASTEXITCODE) { throw "Stop at $stage" }
}
```

## 3. Resolve once and inspect

```powershell
$ready = $false
New-Item -ItemType File -Path (Join-Path $demo 'resolve.started') | Out-Null
$body = @{request_id='p11_s1'; customer_id='C001'; text='Order #4821 arrived damaged, customer wants a refund.'} | ConvertTo-Json
$body | Set-Content -Encoding UTF8 (Join-Path $demo request.json)
Invoke-WebRequest @post -Uri "$api/resolve" -Body $body -OutFile (Join-Path $demo pending.json)
Get-Content -Raw -Encoding UTF8 (Join-Path $demo pending.json) | ConvertFrom-Json | ConvertTo-Json -Depth 50
Confirm-DemoStage pending
$ready = $true
```

Require eligible INR 2,499, pending manager approval, judge ≥0.90 and zero
unsupported claims. Inspect the evidence, applicable refund v3 §2.1 and
electronics §1.1 citations, preview and both action arguments. Require a
damaged-item refund and the exact neutral message checked above. Reject
unsupported claims about payment or delivery. Require zero writes.

## 4. Prove support-agent denial

```powershell
$cleared = $false
if (!$ready -or (Read-Host 'Type CHECK to test the support role') -cne 'CHECK') { throw 'Stopped' }
$ready = $false
$code = 0
try {
    Invoke-WebRequest @post -Uri $endpoint -Headers @{'X-Role'='support_agent'} -Body $decision -OutFile (Join-Path $demo unexpected.json)
} catch {
    $code = [int]$_.Exception.Response.StatusCode
}
"Support HTTP $code" | Tee-Object -FilePath (Join-Path $demo support.txt)
if ($code -ne 403) { throw 'Expected 403' }
Invoke-WebRequest -UseBasicParsing -Uri $req -OutFile (Join-Path $demo forbidden.json)
Confirm-DemoStage forbidden
$cleared = $true
```

Require HTTP 403, recorded rejection, unchanged pending proposal and empty
customer write results. Only the human manager should run the next block.

## 5. Approve once after human review

```powershell
$confirmed = $false
if (!$cleared -or (Read-Host 'Type APPROVE for the reviewed mock refund and exact email') -cne 'APPROVE') { throw 'Stopped' }
$cleared = $false
$manager = @{'X-Role'='manager'}
$decision | Set-Content -Encoding UTF8 (Join-Path $demo decision.json)
Invoke-WebRequest @post -Uri $endpoint -Headers $manager -Body $decision -OutFile (Join-Path $demo approved.json)
Confirm-DemoStage approved
$confirmed = $true
```

Read the two receipts and stored rows. Require manager acceptance before
refund preparation, confirmed success before any email preparation, and
matching action keys and receipt IDs. Compare recipient, subject and body
in the queued row with the approved payload. Queueing proves no delivery.

## 6. Replay the identical decision and inspect the full trace

```powershell
if (!$confirmed -or (Read-Host 'Type REPLAY for the identical manager decision') -cne 'REPLAY') { throw 'Stopped' }
$confirmed = $false
Invoke-WebRequest @post -Uri $endpoint -Headers $manager -Body $decision -OutFile (Join-Path $demo replay.json)
Confirm-DemoStage replay
Get-Content -Raw -Encoding UTF8 (Join-Path $demo replay-trace.json) | ConvertFrom-Json | ConvertTo-Json -Depth 60
```

Pass only with identical response, ordered audit history and rows, one
successful refund, one queued message and no additional dispatch.

## Optional UI inspection

After a successful pending check, use a second dedicated PowerShell at the
repo root with frontend dependencies installed. Use a private window at
http://127.0.0.1:15190/requests/p11_s1 and inspect /approvals and /audit.
Use the API blocks for all decisions. Close the browser before decision calls
and on errors to prevent background reads.

```powershell
Set-Location frontend
$env:API_PROXY_TARGET = 'http://127.0.0.1:18190'
$env:VITE_API_BASE_URL = '/api'
npm.cmd run dev -- --host 127.0.0.1 --port 15190 --strictPort
```

## 7. Shutdown on success or stop

If used, press Ctrl+C in the UI terminal first and close it. In the original
session signal graceful shutdown in order. Wait for in-flight work. If a
job stays active, leave the backend available until the resolver exits and
inspect the job locally. Do not terminate unrelated listeners.

```powershell
foreach ($kind in 'resolver','backend') {
    $job = Get-Variable -Name $kind -ValueOnly -ErrorAction SilentlyContinue
    if ($null -eq $job) { continue }
    [IO.File]::WriteAllText((Join-Path $demo "$kind.stop"),'stop')
    Wait-Job -Job $job | Select-Object Id,State
    Remove-Job -Job $job
}
Remove-Item Env:MOCK_BACKEND_API_KEY -ErrorAction SilentlyContinue
$auth = $null
if (Get-DemoListeners) { throw 'Check remaining listeners' }
$demo
```

Close the dedicated shell. Keep the original directory private even for a
failed attempt. For any future reproduction, require all checks to pass
and review the trace and receipts before recording success.

## Submission evidence inventory

- Retain every original JSON and Markdown pair under results/p11-final/,
  including the three preflight diagnostics, eleven official batches, G47
  HTTP 403 and summary/20261215T060252.135305Z.{json,md}. Export the
  combined summary with the original FAIL verdict and source fingerprint.
- Keep all [five diagnostic pairs](final_evaluation.md), including both
  interruptions and continuations. Export their separate table and the G34
  fallback sequence alongside [official metrics](eval_results.md).
- Include this runbook, revision identifier, both source fingerprints,
  dependency pins, model IDs, frozen index identity, timing settings and
  archived pricing provenance. Include existing dated test logs for 376
  backend passes, 72 focused checks and Ruff, plus any retained UI build
  or test evidence. Label unavailable logs and distinguish recorded counts
  from newly run checks.
- After success export reviewed copies of request.json, decision.json,
  support.txt and pending, forbidden, approved and replay JSON files,
  including each -trace.json and -rows.json. Include screenshots of the
  proposal and citations, 403 and unchanged rows, manager approval,
  successful refund, queued email, ordered receipts and replay equality.
  Keep evidence of failed steps explicitly labeled if the demo stops.
- Git ignores results/, .cache/ (including these databases, checkpoints,
  decisions, locks, audit files and SQLite sidecars), .chroma/, mock.db,
  .env, .env.compose, .venv/ and node_modules/. Keep originals local.
  Build an allowlisted archive of reviewed copies with the relative folder
  structure above. Remove secrets, headers, access tokens, machine paths
  and unrelated account details. Use consistent aliases for sensitive IDs
  across receipts and traces. Include a manifest with UTC dates, redactions
  and SHA-256 hashes of exported copies. Exclude raw stores, environment
  dumps and unreviewed logs. Never force-add ignored files.
