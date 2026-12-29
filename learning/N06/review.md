# N06 · verification record

2026-12-29 · [SPEC.md](../../SPEC.md) v0.1 · branch `agent/codex-nexus` · tested code `2adacc1`. Local single owner, synthetic data from [examples/sources](../../examples/sources) and the existing synthetic week. No private files, provider calls, spend or external delivery.

## Acceptance

| Check | Evidence |
|---|---|
| Clean checkout | `uv sync --locked --offline --no-build` using the local wheel cache followed by `uv run --locked --offline --no-build python -u scripts/check.py --compose`. Ruff, strict mypy on 42 files, 72 local tests and 33 isolated PostgreSQL tests passed. API and demo built. Both CLI comparisons matched. Docker builds can need network access. |
| [Files and formats](../../tests/test_local_files.py) | Denied unknown aliases, duplicate selections, absolute paths and traversal before reading. Rejected ambiguous dates, duplicate event IDs and keys, recurrence rules and exceptions. Equivalent JSON and ICS fixtures normalized to 11:00 UTC. |
| [Real Compose demo](../../scripts/demo_sources.py) | Checked the API mount was read-only. [Linux file checks](../../scripts/probe_mount.py) used a temporary filesystem in the worker container to reject a file symlink, parent symlink, hard link, traversal and an oversized file. Run `42a3b021-e6d6-459f-8bc8-3d239a63dc89` completed all nine steps, one task and one event with source references. After revocation, source items, step results, Inbox and new execution returned 403. Removing the calendar left a tombstone. |
| [Revision and failure tests](../../integration/test_sources.py) | Normalized changes advanced the revision, identical content retained it. The original run read the earlier title. An empty calendar succeeded. Losing the file kept the last success time and produced failed or explicit partial. No old events substituted. A 25-hour-old source was stale. Workspace mismatch returned 404. |
| Cancellation and removal | Held a claim at save, revoked access, then attempted to commit. The result was rejected. Queued and running jobs were cancelled. PostgreSQL had no remaining source revision payloads, derived step outputs or Inbox entries for the revoked source. The other connection remained readable. |
| Upgrade from N05 | Seeded queued background run `81574f22-f6af-484b-b024-4e54a9835bed` with `ffe0f14` on schema 0004. Kept its database volume, upgraded to 0005 and started the queue and sources overlay. The original idempotency key returned the same run. It succeeded with nine steps and exactly one Inbox row. The README PowerShell commands read the selected note and both calendar items. |
| N05 restart regression | Run `76ad3ff7-c630-4576-b936-c4c78f2f60a4` recovered after the worker and Redis restarted. Eight prior steps unchanged, one Inbox item in nine steps with ten attempts. One waiting message during the worker outage. A second run progressed after 10.1 seconds during the local stall. |

## Independent review

Initial range `efc4d69..8b6c9db`. Two medium findings. Three regression cases failed on the initial implementation. The replay case returned 200 after revocation and both catalog changes still exposed step outputs. All seven source integration cases passed after the fixes.

| ID | Correction |
|---|---|
| N06-F1 | Recheck the grant on cached create and refresh commands. Same-key retries return 403 after revocation. |
| N06-F2 | Compute current selection status and access check time separately from last file read. Removed and rebound aliases produce disabled, stop new starts and hide derived history. Workers recheck grants at claim and commit. |

Independent read-only recheck of `8b6c9db..2adacc1` closed both findings. Ship for the N05 upgrade path and fresh installs. One low compatibility note applies only to the intermediate N06 candidate. Replaying a revoke command persisted by that candidate could return 500 because its receipt predates access_checked_at. The candidate had only disposable test volumes, all removed. N05 has no such receipts.

## Boundaries

Read-only Linux mount, one owner and a shared operator catalog for the API and worker. Restart both when changing it. The operator revokes old connections before replacing the underlying directory. Configuration disablement is reversible. Explicit revocation purges linked content in the live database and keeps technical metadata. Host files and backups are outside that removal. This is a synthetic dry-run setup. No production retention job, arbitrary Markdown parsing, local-zone ICS, recurring events, private collections, multi-user access or real model was tested or enabled. The hands-on lesson remains pending.
