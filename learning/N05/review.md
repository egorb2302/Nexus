# N05 · verification record

2026-12-29 · [SPEC.md](../../SPEC.md) v0.1 · branch `agent/codex-nexus` · tested code `ffe0f14`. Local personal prototype. One workspace, one dispatcher and one Celery child. Synthetic week `synthetic-2026-W02-v1`, recorded model responses, zero provider calls or charges. No real Inbox, private sources or external sends.

## Acceptance

| Check | Evidence |
|---|---|
| Clean checkout | Cached wheels via `uv sync --locked --offline --no-build`, then `uv run --locked --offline --no-build python -u scripts/check.py --compose`. Ruff and strict mypy passed on the checked tree. 53 local tests and 26 isolated PostgreSQL tests passed. API and demo images built. N01 JSON matched on Tuesday and Sunday. Docker builds can require network access. |
| [Queue integration](../../integration/test_queue.py) | Concurrent deliveries yielded one claim. Duplicate delivery, expired heartbeat, stale completion and cancellation left no extra results. Rolled back the first and last step transactions, then recovered each from the original pending ID. Temporary failure stopped after three attempts. Permanent calendar failure followed strict or explicit partial policy. Other workspace reads failed. |
| [Worker and Redis restart](../../scripts/restart.py) | Clean run `3e0d3d34-488d-4c9e-ad1f-ce7152c63ffc`. The test worker exited with code 42 after claiming save and renewing its lease. Eight steps, zero Inbox rows. Redis restarted and a standard worker completed the run. All eight earlier step records matched exactly. Nine final steps, ten attempts, one save event and one synthetic Inbox item with the original brief. Repeated start returned the same receipt before and after recovery. |
| N04 compatibility | Started `13a6549` on an isolated volume, published the versions demo and saved one manual step. Upgraded the volume to schema 0004 with `ffe0f14` and queue services running. The original start key returned `8ebcef2f-99cf-463f-bcd9-dd4ca318f610`. The start digest was unchanged. Manual execution finished in four steps with zero worker attempts and no demo Inbox writes. |
| [Normal background start](../../README.ru.md#свой-запуск) | The README PowerShell example with a fresh disposable project returned `509f1d56-46fe-4904-a79b-afe92d7d6d60`. Polled until succeeded. Nine attempts, one Inbox row with task A and the 11:00 meeting. |

## Independent review

Round one `83e9372..b0e11f8` found three medium issues. All three reproduced before fixes. Independent read-only recheck of `b0e11f8..ffe0f14` closed F1–F3 with no open findings for the supported upgrade path.

| ID | Before | Verified correction |
|---|---|---|
| F1 | A stalled local handler blocked the next run beyond 20 seconds. | Deliver the published hard limit to Celery. The test worker checked 10 and 60 second task headers. During a 45-second injected local stall a different run advanced after 10.4 seconds. |
| F2 | After seven seconds with the worker offline, two messages waited in Redis. | The single dispatcher checks the ready queue before publishing. The same probe found one message. PostgreSQL still replayed the unfinished step after Redis restart. |
| F3 | A new background start returned 202 with queue mode disabled. | New starts require explicit queue configuration. Verified 503 with the gate off. The prior receipt remains retrievable, including while disabled. |

Only clean installs and upgrades from the previous module are supported. The internal `b0e11f8` candidate used an earlier form of migration 0004 without timeout_seconds. All candidate databases were disposable and removed. Any retained database from that intermediate commit would require a separate migration. Downgrades require stopped writers and refuse to discard background history.

Not tested here: multiple dispatchers, horizontal scaling, provider calls, real data, schedules, external delivery and host power failure. A PostgreSQL commit only protects effects stored in that transaction. The hands-on lesson remains pending.
