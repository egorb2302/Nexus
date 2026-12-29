# N09 · verification record

2026-12-29 · [SPEC.md](../../SPEC.md) v0.1 · branch `agent/codex-nexus` · tested code `7b7d88cc5f8e6383b590618e4337f11f63992a89`. Personal local workspace, disposable synthetic data, recorded model responses. No private inputs, paid calls, external delivery or deployment.

## Acceptance

| Case | Evidence |
|---|---|
| [Trigger policy](../../tests/test_wallclock.py) | New York 2026-03-08 02:30 moved to 07:00 UTC. November 1 at 01:30 used 05:30 UTC once. The repeated local hour did not start a second run. Lord Howe, Kathmandu, Apia and Monrovia cases also passed. Invalid and unknown zones were rejected. |
| [Manual and automatic runs](../../integration/test_schedules.py) | A manual override on the published schedule root left the occurrence log untouched. Dubai 13:00 gave 09:00 UTC. The calendar included a previous-UTC-day event and excluded following local midnight. The deadline was upcoming. Automatic runs recorded their own occurrence key, schedule ID and scheduled time. |
| Downtime | Four due weekdays produced three superseded entries and one decision for the latest slot. At exactly two hours the latest ran. One second later it was too late. Catch-up disabled suppressed a minute-late run but preserved an on-time run. Resuming after two paused days logged two skips without replay. |
| Concurrency | Rolled back a due transaction and saw no history. Two synchronized transactions then raced on PostgreSQL. One event, one run and one local Inbox item. A pause after queuing allowed that run to finish. A policy edit racing the claim retained exactly one on-time run. |
| Identity and revision | Replayed command returned the original receipt. Changed payload under the same key and stale revision each returned 409. Publishing a second version preserved the old pin. Switched versions after a simulated clock rewind. The same occurrence produced no second run on the new version. The next date used the new version. |
| Grants and failures | Different workspace saw no schedules and received 404 for another history. A manual-only root was rejected. Disabled queue prevented activation. A revoked source recorded source_denied without a run. Pause still worked. |
| [Migration](../../migrations/versions/0008_schedules.py) | Queued an N08 local run on `b0777d1` schema 0007. Upgraded the same PostgreSQL volume to 0008 at `98d41af`. The same key returned `6afc552b-349f-436e-bbe1-247277cf485a`. Nine steps finished with one local item and no schedules created. Migration unchanged at the final revision. Clean migration, seeded upgrade and downgrade refusal with schedules passed. |

## Independent review

Initial read-only review of `98f7c46..98d41af` requested three corrections. Six new regression cases failed on that implementation. A fresh confirmation of `98d41af..7b7d88c` closed all three with a ship verdict for N08 upgrades and fresh installs. The lead ran the suites.

- **C3, medium.** Changing catch_up alone could advance the cursor and mark the current event reconfigured. Preserve the cursor for policy edits. Three cases cover the first minute and both directions of the late-run switch. Also tested a concurrent PATCH and tick.
- **SplitDay, medium.** A single UTC interval misclassified a fold across midnight. For America/Goose_Bay the event at 2009-11-01 03:30 UTC belongs to October 31. Pinned calendar indices and matching deadline references are based on each timestamp's local date. Both dates and the due-state checks passed.
- **Seconds, low.** Searching by minutes rounded a historical gap forward by 30 seconds. Resolve the first valid instant to second precision. Africa/Monrovia 1972-01-07 midnight now maps to 00:44:30 UTC.

The unreleased intermediate `98d41af` used a different local-day snapshot shape. Its triggered runs and saved briefs are outside the upgrade path. Those test volumes were disposable and removed. N08 has no such records. Existing N08 snapshots continue to use the UTC default.

## Clean checkout

Ran `uv sync --locked --offline --no-build` using the local cache, then `uv run --locked --offline --no-build python -u scripts/check.py --compose`. Docker builds may need network access. Ruff format and lint passed, strict mypy passed on 59 files, 115 local and 81 PostgreSQL tests passed. API and demo built. Both CLI comparisons matched.

- [Recovery](../../scripts/restart.py) run `2aa9f356-d61e-4f45-bafc-705a3787ade6` preserved eight committed steps and completed nine in ten attempts with one Inbox entry. A second run advanced after 10.1 seconds despite a stalled handler.
- [Selected files](../../scripts/demo_sources.py) run `9d6cfb88-c9a8-49f6-b38e-ce0457128827` returned one task and one meeting. Revocation denied access and a new run. All three [daily scenarios](../../scripts/demo_daily.py) passed.
- [Schedule demo](../../scripts/demo_schedule.py) ran the manual New York gap with no personal Inbox entry. API polling dispatched actual run `5b06f1dd-2076-48f4-92c8-09ee020aaf74` for `2026-12-29|17:47|UTC|first-fold-next-valid-v1`. The real Celery worker wrote one simulated local item. PATCH paused the schedule and cleared the displayed next time. Disposable Compose stacks were removed.
- Parsed the PowerShell examples in the N09 README section. HTTP commands were exercised by the Python demo and API tests.

## Boundaries

Two planner transactions raced against one isolated PostgreSQL instance. DST and laptop sleep were simulated by controlling the planner clock. The independent real-time check used the host clock without changing it. The API must run with the queue enabled for automatic polling. A catch-up captures the files available when processing resumes. This is a local synthetic test, with no unattended real inference, external actions, production retention or private pilot. [Hands-on practice](index.md) remains pending.
