# N03 · verification record

2026-12-29 · [SPEC.md](../../SPEC.md) v0.1 · branch `agent/codex-nexus` · tested code `9504e80`. Local demo only. Dataset `synthetic-2026-W02-v1`, recorded model revision stored as metadata. No provider calls, real data or external delivery.

## Acceptance

| Check | Evidence |
|---|---|
| Clean local checkout | `uv sync --locked --offline --no-build` from cached wheels and `uv run --locked --offline --no-build python scripts/check.py --compose` exited 0. Ruff and mypy clean. 45 existing tests plus 7 PostgreSQL integration tests passed. API and demo images built. N01 JSON matched on Tuesday and Sunday. Docker builds may need network access. |
| Migrations | [Fixture](../../integration/conftest.py) starts a separate, ephemeral PostgreSQL 18.7. Empty database → head → base → 0001 → seeded row → 0002 → repeat head. The existing row survived. The initial trigger name was reserved syntax. Renamed it before the first successful migration. |
| Cold startup | `docker compose -p nexus-n03-cold up --build --wait api` created fresh data and socket volumes. Both containers became healthy. Schema 0002, database listen_addresses empty, API published only on 127.0.0.1:3730. |
| Version pinning | [Demo](../../scripts/demo_versions.py) through actual HTTP created a v1 run with limit 5, published v2 with limit 2 and reported only brief changed. [Tests](../../integration/test_storage.py) also moved a card and verified the digest stayed equal, checked direct mutation rejection and workspace filtering. |
| Restart and replay of commands | Read GET /runs/{id}, removed and recreated both containers preserving the volumes, then read the same run. The complete response matched exactly, 9,462 characters. Running the demo again returned the same IDs. SQL counts before the separate two-tab exercise were 1 workflow, 2 versions, 1 run, 5 commands. Disposable Compose projects and their volumes were removed after verification. |
| Concurrent edits | Two clients at revision 1 produced 200 and 409. Only the successful coordinates persisted. Parallel publishes with the same key returned one version. Distinct keys produced consecutive numbers. The [PowerShell exercise](index.md) also returned 409 stale_revision and retained limit 2. |

## Independent review

Initial range `abbb167..6e060d5`. No critical or high findings. Fix range `6e060d5..9504e80` received fresh independent confirmation with all four findings closed.

| Finding | Before and after |
|---|---|
| F1 medium | Socket readiness alone also succeeded on a temporary PostgreSQL process. The health check now requires the final server at PID 1. Verified temporary process exclusion and cold startup. |
| F2 medium | A request with a foreign host was accepted. Storage now requires loopback Host and, when supplied, matching browser Origin. Integration tests confirm 403 on foreign headers. |
| F3 low | A non-finite graph configuration value returned 500 at fingerprinting. It now returns 422 before key reservation. |
| F4 low | Wrapped graph errors omitted the location. Tests now check nested node ID and edge index. |

N03 persists a queued request. Worker execution, recovery between steps, user authentication and live data are outside this module. No personal pilot or lesson completion claimed.
