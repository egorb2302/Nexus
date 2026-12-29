# N04 · verification record

2026-12-29 · [SPEC.md](../../SPEC.md) v0.1 · branch `agent/codex-nexus` · tested code `13a6549`. Local synthetic dry runs only. Inputs from `synthetic-2026-W02-v1`, recorded titles, UTC 09:00. No provider calls, spend, external delivery or real Inbox writes.

## Acceptance

| Check | Evidence |
|---|---|
| Clean checkout | `uv sync --locked --offline --no-build` from cached wheels followed by `uv run --locked --offline --no-build python scripts/check.py --compose`. Exit 0. Ruff clean, strict mypy on 28 files, 53 local tests and 17 isolated PostgreSQL tests passed. Both images built. N01 JSON matched on Tuesday and Sunday. Docker builds may use the network. |
| [Graph tests](../../tests/test_engine.py) | Active diamond with reversed node and edge arrays produced the same ordered results, A and B. Cycle rejected at planning. Both condition ports exercised. A skipped mandatory input blocks a mixed-input merge. Equal revisions deduplicate and distinct revisions survive. |
| [PostgreSQL tests](../../integration/test_execution.py) | One row per step even with concurrent execute calls. Repeat commands did not duplicate steps or events. Queued and running cancellation were terminal. A late cancellation returned 409. Workspace mismatch returned 404. Cursor after event 3 returned exactly the suffix. |
| [Five HTTP runs](../../scripts/demo_execution.py) | Repeated on the final image. Morning yielded one A and the 11:00 meeting. Branch chose yes, skipped few and succeeded. Unavailable mandatory calendar failed and blocked downstream nodes. Explicit merge v2 produced partial with a warning and A. Cancellation left just start. |
| Upgrade from N03 | Ran the N03 image at 9504e80 with the original versions demo. Upgraded the same database to 0003 on the N04 candidate, read the original v1 queued run and executed one step. Recreated both containers preserving volumes. Step data matched exactly. Manual execute continued at extract, then brief and save, with seven total events. The final image at 13a6549 still read the v1 run as succeeded. Test containers and volumes removed. |

## Independent review

Initial range `4712ec7..a0c33a6`. No critical or high findings. All three new regression tests failed on the initial range and passed at `13a6549`.

| ID | Finding and correction |
|---|---|
| F1 medium | Duplicate A consumed the extraction cap, hiding B. Deduplicate by revision before title conversion and applying the cap. Verified A and B with limit 2 and a 24-hour filter. |
| F2 medium | A blocked strict merge without a failed source produced a null run reason. Fall back to the causal blocked code. Run and final event both show required_input_skipped. |
| F3 low | A queued demo fault reference could survive an incompatible downgrade. Refuse downgrade with these references, N04-only node contracts or execution history. Seeded rollback test preserves the queued request. |

Independent confirmation of `a0c33a6..13a6549` closed F1–F3. One low operational limitation remains. Offline downgrades only. Stop the API and other writers first, since a write between the migration checks and table removal would invalidate the checks. Documented in the [README](../../README.ru.md#n04--исполнение-графа).

N04 uses a bounded sequential driver. Recovery was manual at a committed step boundary. No broker, automatic retry, mid-handler recovery or SSE delivery was tested. Learning remains pending.
