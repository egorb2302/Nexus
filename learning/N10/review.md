# N10 · server and headless editor checkpoint

2026-12-30 · [SPEC.md](../../SPEC.md) v0.1 · branch `agent/codex-nexus` · tested code `fd04845c368ff8d5ca9636e41cef56dede9e28f1`. Local personal scope. Synthetic data only. No external delivery, paid model calls, deployment or private data.

## Verified

- [Server integration](../../integration/test_editor.py) saved nine nodes, full layout, edited threshold and a broken edge. Repeated save returned the same revision. Wrong revision yielded 409. Both validate and publish located the mismatch at edges.3.to with actual and expected ports and payload types. Unrecognized config did not persist or appear in the error. Correction yielded version 1 from revision 3.
- [Client tests](../../web/tests/session.test.mjs) exercised debounce, undo, redo, edits during an outstanding request, lost save and publication replies, stale revisions, safe integer bounds and malformed endpoints.
- [Live local round trip](../../web/tests/roundtrip.mjs) used Node 24, the real API and a disposable Compose PostgreSQL database. The first exercise found the registry uses a local JSON Schema reference for Positive. Resolve it before defaulting integer fields. Final run created workflow `96bee19e-1c45-4238-8221-92dda10f492a`, restored all nine nodes and fractional layout, changed hours to 72, caught the stale tab and published revision 3 as `c8eaea91-663d-4db2-a34b-41b1c0c95996`. Reopening and retrying kept the same published ID. After publication the draft retained 9007199254740993 hours through reload and a layout change. Test stack and both volumes removed.
- `uv run --locked python scripts/check.py` passed Ruff, mypy and 115 tests. `uv run --locked python -m pytest integration` passed 82 tests. API image built, optional Compose file validated. TypeScript check passed. `npm --prefix web test` passed 8 tests. See [reproduction](../../README.md#n10--работа-с-черновиком).

## Independent review

API `c4da54c..c62792a` shipped with no findings. Headless core `c62792a..0c44dbb` received two medium findings and one low finding. Fixes in `7d96b59` use a stable publication key after reopening, reject potentially lossy configuration before edits and check the whole port address. Tests cover each case.

Independent confirmation closed all three fixes and identified a remaining inability to open existing drafts with valid large integers. The subsequent transport in `fd04845` reads the exact token and writes it through raw JSON. Older runtimes without exact JSON support fail explicitly on these values.

Independent review of `7d96b59..fd04845` confirmed exact restoration of the four integer fields under Node 24 and closed the residual with no new findings.

## Remaining scope

Egor chose comp A. The local front hook rejected the asynchronous pick as prompt evidence and blocked writing web/index.html. The React Flow screen, browser build, mounted asset check, mobile and desktop workflow, visual review and owner exercise are pending. This checkpoint does not close N10.
