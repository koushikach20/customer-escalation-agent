# Reviewer evidence

The submission runs through [local Docker Compose](../deployment.md). These reviewed summaries cover synthetic customer records, recorded model runs and local software checks. You can inspect them without credentials, provider calls or historical databases.

| Reviewer question | Evidence |
|---|---|
| Did the full benchmark pass? | [Official results and category scores](official-benchmark.md) · **FAIL**, 47/47 scored |
| What changed later? | [Separate targeted diagnostics](post-fix-diagnostics.md) · 8/11 golden passes, revised full-set accuracy unmeasured |
| Did authorization precede execution? | [S1 manager review and replay](manager-approval-replay.md) · one mock refund, one queued email |
| What happened when providers or verification failed? | [G34, G47 and G17](provider-reliability.md) · natural recovery, controlled failure and rejected draft |
| Can the application run locally? | [Docker acceptance](docker-acceptance.md) · build, health, routing, storage and measured peaks |
| Where are implementation and report sources? | [Source inventory](source-inventory.md) |

The official run and later diagnostics used different builds. Neither includes the separate manager demonstration. The [frontend record](../frontend.md) covers 47 passing frontend tests and the previously verified 376 backend tests. Those counts measure software regressions independently of model performance.

## Reviewed screenshots

**Offline fixtures, P12.2.** Chrome rendered the built frontend against a read-only synthetic API. “API connected” refers to that fixture. The audit's six example events and pending proposal illustrate the UI. They are separate from S1's recorded 21-event service demonstration. The evaluation screen displays static historical measurements.

| Suggested use | Image |
|---|---|
| README workflow preview | [Proposed amount, grounding, citations and disabled reviewer action](screenshots/request-desktop.png) |
| Report, authorization | [Pending manager queue](screenshots/approvals-desktop.png) |
| Report, audit | [Numbered timeline](screenshots/audit-desktop.png) and [390-pixel layout](screenshots/audit-narrow.png) |
| Report, results | [Evaluation and diagnostic sections](screenshots/evaluation-desktop.png) |

For the final recording, capture the current dashboard and manual complaint entry, an actual approval pause, confirmed mock refund followed by queued mail, an escalation ticket, and a missing-information outcome. Include the local startup and recorded reliability sections if time permits. Label fixtures and archival examples. Keep credentials and raw traces off screen.

The private archive retains timestamped originals. Published summaries omit runtime databases, raw provider bodies and execution identifiers. See [the project specification](../SPEC.md) for the intended workflow.
