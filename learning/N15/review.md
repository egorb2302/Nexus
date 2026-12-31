# N15 local verification

Baseline `843efc5`. The [exercise](index.md) uses synthetic inputs and the existing owner approval simulator. The agent is an explicit API follow-up to a local Inbox item. The editor and published graph contracts are unchanged.

## State and recovery

LangGraph 1.3.6 routes a narrow cursor through lexical search, hybrid search, citation verification and optional approved simulation. PostgreSQL stores the current checkpoint, pending references, verified references and bounded event history. Only the tool name enters graph state. The query stays in the active checkpoint until completion or invalidation. The controller makes no model calls.

A session advisory lock serializes commands for one agent. A workflow run lock serializes shared budget reservations. Each attempt is committed before the tool executes. The N12 simulation and its final checkpoint use the same transaction. An interruption with no recorded simulation outcome requires reconciliation. Runtime checks include a 10-second transaction timeout and a 2-second statement timeout during tool work.

Migration 0011 creates the checkpoint and event tables. Collection revisions clear affected evidence and invalidate the review. Revoking the grant or deleting the Inbox item removes its checkpoint. The tool ledger continues to count spent attempts. Migration 0012 persists recovery priority, backfills accepted work and defers the first 30 claimed jobs for 30 seconds. Recovery checks run with the local API. The optional Celery queue is unnecessary for this follow-up.

## Results

- Ruff formatting and lint passed. Mypy passed on 86 files. The locked dependency graph resolved. Both API and queue Compose configurations validated.
- 151 Python unit tests, 115 PostgreSQL integration tests, 17 web unit tests and 11 Playwright cases passed. Integration cases exercise the shared ceiling, concurrent step receipts, accepted requests after restart, a batch of 30 denied jobs followed by an eligible job, grant revocation, redaction, superseded approvals, interrupted tool reservations, uncertain simulation and a lost response after commit.
- The disposable demo exhausted a one-tool budget. The second agent resumed after API restart and recorded lexical → hybrid → citation → simulate. Another API restart and repeated resume preserved one simulation event. No external transport was active.
- Independent reviews identified reservation rollback, stale receipts, evidence retention, synchronous resume and recovery fairness. Follow-up review confirmed the fixes.
- The local installation upgraded to schema 0012. The workflow checksum remained unchanged. API and database were healthy, the editor returned HTTP 200 and the running API loaded LangGraph 1.3.6.

## Limits

The machine's concurrent build guard blocked a fresh API image build. Local and disposable checks used the installed Python 3.14 image with current source, migration files and the five new pinned Linux dependencies mounted read-only. A clean Docker image build remains unverified. The controller checks reference availability. Factual relevance, owner practice and the real pilot remain open. No external channel or new editor control is included.
