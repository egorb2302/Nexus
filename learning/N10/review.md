# N10 · visual workflow editor

2026-12-30 · [SPEC.md](../../SPEC.md) v0.1 · branch `agent/codex-nexus` · tested code `fd04845c368ff8d5ca9636e41cef56dede9e28f1`. Local personal scope. Synthetic data only. No external delivery, paid model calls, deployment or private data.

## Verified

- [Server integration](../../integration/test_editor.py) saved nine nodes, full layout, edited threshold and a broken edge. Repeated save returned the same revision. Wrong revision yielded 409. Both validate and publish located the mismatch at edges.3.to with actual and expected ports and payload types. Unrecognized config did not persist or appear in the error. Correction yielded version 1 from revision 3.
- [Client tests](../../web/tests/session.test.mjs) exercised debounce, undo, redo, edits during an outstanding request, lost save and publication replies, stale revisions, safe integer bounds and malformed endpoints.
- [Live local round trip](../../web/tests/roundtrip.mjs) used Node 24, the real API and a disposable Compose PostgreSQL database. The first exercise found the registry uses a local JSON Schema reference for Positive. Resolve it before defaulting integer fields. Final run created workflow `96bee19e-1c45-4238-8221-92dda10f492a`, restored all nine nodes and fractional layout, changed hours to 72, caught the stale tab and published revision 3 as `c8eaea91-663d-4db2-a34b-41b1c0c95996`. Reopening and retrying kept the same published ID. After publication the draft retained 9007199254740993 hours through reload and a layout change. Test stack and both volumes removed.
- `uv run --locked python scripts/check.py` passed Ruff, mypy and 115 tests. `uv run --locked python -m pytest integration` passed 82 tests. API image built, optional Compose file validated. TypeScript check passed. `npm --prefix web test` passed 8 tests. See [reproduction](../../README.ru.md#n10--работа-с-черновиком).

## Independent review

API `c4da54c..c62792a` shipped with no findings. Headless core `c62792a..0c44dbb` received two medium findings and one low finding. Fixes in `7d96b59` use a stable publication key after reopening, reject potentially lossy configuration before edits and check the whole port address. Tests cover each case.

Independent confirmation closed all three fixes and identified a remaining inability to open existing drafts with valid large integers. The subsequent transport in `fd04845` reads the exact token and writes it through raw JSON. Older runtimes without exact JSON support fail explicitly on these values.

Independent review of `7d96b59..fd04845` confirmed exact restoration of the four integer fields under Node 24 and closed the residual with no new findings.

## Editor and browser acceptance

Egor confirmed A in plain chat. Local UI range `8601961..828639ed35b6e0447feffc94bec97a008793e144`. The built React Flow editor is served from the API origin at /editor/ with a redirect from / when mounted. No remote, account credentials or model access are needed. TypeScript, Vite, 8 Node tests, Ruff, mypy, 115 Python tests and 82 PostgreSQL integration tests passed. Vite reported dependency directive warnings and a 504 kB minified chunk (166 kB gzip). No browser runtime errors in the full capture.

[Isolated browser runner](../../scripts/check_editor.py) mounted the build on a random loopback port and removed its temporary database, network and containers. The [client round trip](../../web/tests/roundtrip.mjs) published revision 3 of caee76f5 as 42b56d58 and replayed the same receipt. [Eight Playwright tests](../../web/tests/editor.spec.ts) passed on Edge in 21.9 seconds. They exercised numeric input, dragging, undo/redo, layout restoration, workflow creation from a manual trigger, type mismatch and reconnection, publishing, two-tab conflict recovery, lost responses, hidden-edge repair, startup failure recovery, deliberate zoom and touch. Settings come from the registry. The API rejects unrecognized keys before persistence.

Independent review of `d091a6e` raised four medium issues. Changes at `893838d` preserved tab selection and provisional create requests, exposed missing edges by validation index and kept the picker accessible on load errors. Confirmation found a remaining copy retry risk after intervening edits. At `828639e` the same provisional session replays its pending command before saving the latest edit. The regression checks a single copy with 46 hours after reload and the original with 49. Independent review confirmed the fix and test isolation. The remaining README finding was corrected to use the temporary test runner.

## Visual evidence and limits

The first finish pass requested a full capture. The next pass found runaway wheel zoom, small phone labels and missing state evidence. Ordinary wheel input now preserves zoom. The narrow composition uses larger type, and the laptop palette fits all groups. The independent final pass returned SHIP after reviewing the 1536 × 1024 reproduction, five viewport sizes, hover and scroll frames, validation, conflict, picker and mobile controls.

Automated front-check remains failed on F2 (no X links in this private utility) and G1 (centered command bar and inset heading in the chosen comp). No fake social links or layout substitution. All five widths, 320, 375, 1280, 1440 and 1920, had zero horizontal overflow. Evidence is local under `.impeccable/review/`. No visual gate pass, design acceptance, remote deployment or owner practice is claimed.
