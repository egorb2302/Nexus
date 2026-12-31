# N12 local verification

Baseline `0ced310`. The [owner exercise and pilot worksheet](index.md) are separate from these tests. No personal pilot outcomes have been recorded.

## Synthetic schedule

The integration suite advanced the planner through January 5–11, 2026 at 09:00 UTC. The test invoked the worker handler twice for each of the nine step deliveries on each date against isolated PostgreSQL. All seven scheduled occurrences completed. Each produced one Inbox item, nine attempts, zero provider calls, zero simulated cost and no automatic proposal. The rehearsal exercised the worker directly without a Redis broker.

| Day | Waiting tasks | Meetings |
| --- | --- | --- |
| Mon 5 | None | 1 |
| Tue 6 | A | 1 |
| Wed 7 | B, D | 1 |
| Thu 8 | D | 1 |
| Fri 9 | None | 1 |
| Sat 10 | E | 0 |
| Sun 11 | None | 0 |

A second graph from [brief.json](../../examples/brief.json) used four existing nodes. It produced a task list without calendar entries. Rejecting the proposal preserved the original result.

## Verification

- `uv run --locked python scripts/check.py` passed Ruff, mypy and 122 tests including blank, date-only, partial and completed pilot sheets.
- `uv run --locked python -m pytest integration` passed 101 tests with an isolated PostgreSQL database. The suite exercised duplicate commands, concurrent simulations, recipient and whitespace changes, expired requests, rotated grants, revoked sources, deletion, rejection, return and replay isolation. An interrupted sample prevented downgrade until API recovery. Migration 0009 upgraded and rolled back on a disposable database.
- `npm --prefix web test` passed 13 tests including exact invisible characters and separated edits. The comparison uses code points. For changes exceeding 256 insertions and deletions combined the viewer shows both complete escaped values without inline highlighting.
- TypeScript and Vite built the editor with existing third-party directive and bundle size warnings. The isolated Edge suite passed 10 tests including a failed review fetch, retry, a competing edit, a rejected proposal and a separate simulation. Local captures cover 320, 375, 1280, 1440 and 1920 px. The on-machine stack reused the existing Python image with source, migrations and built editor mounted read-only. Temporary Compose stacks removed.
- Independent reviews prompted a downgrade guard for pending samples, separate planned and observed pilot counts, invisible character escaping, distinct changed spans and grouped mobile decisions.

## Limits

Local simulator only. The optional pending state is attached to the saved Inbox item. The graph is already complete and does not occupy a worker. Expiration is checked on access and atomically on decision or simulated delivery. No send provider, real model call, personal data or paid service was used. No release or visual gate acceptance is claimed.
