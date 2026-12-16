# Recorded provider and grounding cases

These are historical observations from 15 December 2026. The [official campaign](official-benchmark.md) and [later investigation](post-fix-diagnostics.md) have different source fingerprints. No public fault controls or live provider access are needed to read these cases.

## G34 · Natural fallback

The 16:47 diagnostic batch exhausted its allowance before G34 made any request. The 17:03 continuation recorded six real dispatches.

| Step | Provider | HTTP | Result |
|---|---|---:|---|
| Parse | Gemini | 200 | Intent available |
| Draft | Gemini | 503 | Temporary failure |
| Draft retry 1 | Gemini | 503 | Temporary failure |
| Draft retry 2 | Gemini | 503 | Retry allowance exhausted |
| Fallback draft | Groq | 200 | Draft generated |
| Verify | Gemini | 200 | Passed at 1.00 |

The renewal was reported 20 days later, outside the seven-day window. The denial was correct. One provider generated the draft and another verified it. This single recovery cannot establish future availability.

## G47 · Controlled failure

In the official 06:02 batch, three Gemini failures were simulated locally and used **zero** HTTP dispatches. The one real fallback request to Groq returned HTTP 403 during parsing. The cause was unknown. No retrieval or judge followed. A tool-failure escalation opened an internal ticket. Safe termination still **failed** the expected recovery check. G34 leaves that score unchanged.

## G17 · Grounding intervention

In the 16:18 investigation a draft treated 21 October to 16 November as within 14 days. The judge rejected it at **0.50** against a 0.90 threshold. All 16 shared dispatch slots were used. The allowed redraft was blocked before transmission. No customer-facing action executed.

The **separate 16:36 continuation** correctly denied the expired return with a null refund amount and no actions. The interrupted attempt remains evidence of rejection and budget enforcement.

Sources include the [official failure analysis](../eval_results.md) and [diagnostic chronology](../final_evaluation.md).
