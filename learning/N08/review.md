# N08 · verification record

2026-12-29 · [SPEC.md](../../SPEC.md) v0.1 · branch `agent/codex-nexus` · tested code `b0777d14c45d46a2e771102f31cd9a215eacdd2d`. Personal, single local workspace. Synthetic inputs only. No private files, real model, paid usage, external delivery or deployment.

## Acceptance

| Case | Result |
|---|---|
| [Tuesday](../../integration/test_daily.py) | At 09:00 UTC, two copies of A became one task with 176400 seconds waiting. B at 47 hours and completed C were excluded. Design review remained at 11:00 UTC. Both source links returned the original items. |
| [Boundary and order](../../tests/test_daily.py) | One second above 48 hours passed. Exactly 48 hours with an explicit offset and one second below failed the predicate. Different references with identical titles remained distinct. Deadlines ranked before undated tasks, then oldest waiting time, before the final limit. Due time equal to the briefing time remained due today. |
| Model and source errors | Unavailable model returned partial with two warnings, no narrative and both facts. Repeated invalid extraction retained explicit data. A failed calendar yielded partial with a warning and no old meetings. A successful empty Sunday returned succeeded. Missing required notes blocked saving. |
| Delivery and access | Repeated commands and double delivery of every background message produced one item per run and node. A different workspace saw no entries. A dry run stayed outside the feed. Repeated DELETE removed the local item and links, preserved steps and did not recreate the item on execute. |
| Pinned source | Changed the Markdown file after creating a run. The old title, revision and deadline survived. Missing calendar retained last success time. Disabled catalog hid feed, detail and source links. Revocation purged the database row. |
| Upgrade | On N07 `b6885f2` schema 0006, queued dry run `2722c22e-2531-4bdc-9921-4f85459c4c61`. Reused the same volume at `e87804b` schema 0007. The original key returned the same run, nine completed steps, one test receipt and zero local entries. No migration or runtime changes in the following review fix. |
| [Rollback](../../migrations/versions/0007_inbox.py) | Clean upgrade, empty downgrade, seeded upgrade and repeated upgrade passed. Five independent PostgreSQL probes confirmed refusal for a local run, each of the three new graph contracts and persisted due_at in isolation. |

## Independent review

Round 1 covered `d31bdcd..e87804b` and requested changes. Round 2 independently inspected `e87804b..b0777d1` and confirmed the following three fixes. Ship with two documentation notes. Reviews were read-only. The lead ran the tests.

- C1, medium. The initial script defaulted to port 3730. Five calls against the disposable upgrade stack demonstrated that it left five rows. [The corrected demo](../../scripts/demo_daily.py) uses a unique project, a random loopback port and cleanup in finally. The interactive test on port 63057 started empty. Three entries appeared. The README PowerShell commands read the offline warnings and original note A. Enter removed both volumes, containers, API image and network.
- C5, low. The combined downgrade test could hide a missing guard. Added separate [fixtures](../../integration/test_daily.py) for all five conditions.
- README, low. Documented local versus dry_run, the updated file example and the feed, detail, source and deletion routes.

The final documentation commit includes the linked walkthrough and this report. The README example now chooses row zero when only one scenario is requested and guards an empty task list. PowerShell interpolation checked with one and three rows.

## Clean checkout

Ran `uv sync --locked --offline --no-build` against the local cache and `uv run --locked --offline --no-build python -u scripts/check.py --compose`. Docker builds may need network access. Ruff formatting and lint passed, strict mypy passed on 53 files. 103 local and 64 isolated PostgreSQL tests passed. API and demo images built. Local CLI and Compose JSON matched on January 6 and 11 at 09:00 UTC.

- [Worker recovery](../../scripts/restart.py) run `7f6e9260-d412-4511-9e4b-abab5ea2f049` had one waiting message after seven seconds. Worker exited after claiming save. Eight steps survived. Recovery ended with nine completed steps, ten attempts, two simulated calls, one local item and the original receipt. Another run advanced after 10.4 seconds during a local stall.
- [File demo](../../scripts/demo_sources.py) run `c2065401-7b72-440c-bcfd-f59f3b33074a` confirmed a read-only mount, one overdue task at 08:30 UTC and one event. Revocation emptied the feed, hid the source link and prevented a new run.
- [Daily demo](../../scripts/demo_daily.py) on a fresh isolated database returned succeeded for `bc5bf69c-19dd-4769-9aaf-3e23ee2d62bb`, partial for offline `ff8aa7ea-82f0-46ff-a688-3bf61f852f30` and partial for missing calendar `a89cc1d9-1762-493b-9c36-64ac1b8e9bba`. Its source assertions and cleanup passed.

## Boundaries

These run IDs identify disposable tests. Reruns create new IDs. The fixed clock is 09:00 UTC on the selected date. Local delivery is explicit and the demo uses synthetic inputs and recorded models only. No recurring schedule, time zone selection, visual editor, real provider quality test or private pilot. Owner deletion removes the local item and its links. Historical steps remain subject to source revocation and database lifetime. Timed retention is pending. The [learning exercise](index.md) remains pending.
