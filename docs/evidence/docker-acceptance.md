# Local Docker acceptance · 16 December 2026

**Passed on Linux AMD64** using Docker Desktop, Engine 28.3.2 and Compose v2.39.1. The complete application runs locally. No public deployment was made. Local Compose retains private service networking, retrieval, durable approval and replay state within the zero-payment constraint. Live generation still requires independently available free provider quota.

## What was verified

- Both original Dockerfiles built with the pinned dependencies. Direct OneDrive transfers failed on reparse points. Streaming regular file contents in filtered tar contexts resolved the build failure. See the [fresh-clone runbook](../deployment.md).
- The isolated `p12final` project initialized a fresh index and model cache, then verified offline retrieval. API, enterprise and Nginx passed health checks. The enterprise probe authenticated a seeded order read.
- Only loopback port 18082 was published for this acceptance. The same-origin health route returned OK. An unknown API request returned JSON 404. Nine SPA paths, including both request-detail forms and `/evaluation`, returned the app shell. The bundle contained Evaluation & Reliability.
- Separate named volumes held enterprise state, API audit and checkpoints, and retrieval assets. The databases and index were present before shutdown. Volumes were preserved. The earlier P10 restart test separately verified database markers after recreation. P12.3A did not repeat that mutation.
- No live generation, benchmark, customer email or refund was required. HTTP shell checks cover routing. [Browser captures](README.md) use separate P12.2 fixtures.

## Measurements

| Stage | Elapsed | CPU seconds | Peak MiB |
|---|---:|---:|---:|
| Fresh model download, indexing and verification | 72.101 s | 77.811 | 570.07 |
| Offline load and first query | 28.357 s | 34.933 | 376.17 |
| 15 further warm hybrid searches | 1.530 s | 9.145 | 376.17 |
| Warm Compose startup to healthy frontend | 83.612 s | — | — |

| Running service | Current MiB | Lifetime peak through initial checks, MiB |
|---|---:|---:|
| FastAPI | 445.00 | 457.37 |
| Mock enterprise | 39.90 | 62.61 |
| Nginx | 10.84 | 13.55 |

Sequential cgroup readings totaled **495.74 MiB** at idle. Docker stats separately totaled 492.28 MiB. Individual peaks occurred at different times. No synchronized stack peak or concurrency capacity was measured. The two offline retrieval rows share one standalone container and cumulative high-water mark. Do not add them to FastAPI. Warm startup excludes builds and fresh preparation.

Docker listed the backend at **2.61 GB** and frontend at **93 MB**. These are image sizes. Chroma occupied 760 KiB and model assets 89,600 KiB. The Linux VM had 12 CPUs and 11.53 GiB available. Measurements exclude Windows and Docker Desktop host overhead. These single observations are not minimum specifications or cloud measurements.

Provenance includes the private P12.3A measurement log and the [P10 deployment record](../deployment.md).
