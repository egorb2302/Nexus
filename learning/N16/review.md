# N16 local verification

Baseline `c6f2451`. First N16 commit `f6c990a` received independent Codex review with nine findings; first correction `6d86467`/`d95177c` fixed them and received a second independent review with three remaining findings; second correction `74370ef`/`faa6033` fixed them and received a third independent review with one remaining P1: a live worker can lose its PostgreSQL advisory-lock session, outlive its lease after 61 seconds, and send after recovery/reconcile/retry replaced the delivery.

## Third correction pass — dispatch ownership across DB session loss

- `nexus/locks.py` now combines a single-host OS file lock (`NEXUS_DISPATCH_LOCK_DIR`, default `<temp>/nexus-dispatch-locks`; msvcrt on Windows, fcntl on POSIX) with the PostgreSQL advisory lock. A live worker keeps the OS file lock if its DB lock connection is invalidated/lost; recovery, reconcile, revoke and new attempts see in-flight (`recover_stale` returns 0; APIs return `409 delivery_in_progress`) and cannot dispatch a replacement. Actual worker process death releases the OS file lock so lease-expiry recovery works normally. No DB transaction is held across HTTP. Compose API mounts `/tmp` tmpfs for the lock dir.
- Deployment limit: supported single-host/shared lock directory only; multi-host coordination not provided/verified. Handoff corrected to remove the unconditional stale-worker guarantee.
- Two deterministic regression tests added (21 review tests total):
  - `test_lost_database_session_with_live_worker_preserves_dispatch` — pauses after real fence returns send, captures and invalidates worker's PostgreSQL advisory lock connection while worker lives (OS lock remains), expires lease 61s in DB, assert recovery 0, reconcile/new attempt/revoke `409 delivery_in_progress`, release worker, exactly one fake send, delivered receipt message 5001 persists, post-delivery attempt no duplicate.
  - `test_actual_process_death_releases_interprocess_dispatch_lock` — child process holds shared OS+DB lock; parent expired sending delivery sees recovery 0 while child alive; kills child; bounded retry sees recovery 1 → unknown → reconcile not_delivered → fresh attempt delivers once.
- Prior 19 review regressions preserved (post-fence conflicts, expired lease skip, worker loss, invalid credentials active-send delivered/unknown, 0013/0014 legacy cursor migrations, source locks, receipts/uncertainty).

## Second correction pass — red then green regression evidence

New tests in `integration/test_telegram_review.py` (7 added, 19 total) reproduce every second-review scenario using `FakeClient` and disposable PostgreSQL only:

1. **Post-fence revoke race** — pause worker immediately after `_fence` returns `send` before `send_message`; baseline at `d95177c` allowed revoke 200 and then sent one message. Fixed code holds workspace PostgreSQL session advisory dispatch lock across claim/fence/send/finish; revoke, disable, approval supersession, and competing attempt all return `409 delivery_in_progress`, connection remains enabled, delivery visible in `sending`; releasing worker sends once; subsequent revoke succeeds and no new dispatch occurs.
2. **Post-fence lease/recovery/reconcile/new key race** — at same pause expire lease, run `recover_stale` (returns 0; skips in-flight), reconcile unknown part (409 in-flight), attempt new key (409 in-flight); release worker yields exactly one send. Separate real-worker-loss test with no session lock: expired sending row recovers to `unknown` with uncertainty token, reconcile `not_delivered` -> `ready`, fresh attempt sends once.
3. **Invalid credentials during active send** — first worker paused inside fake `send_message` (2-part message), second attempt with distinct key gets `getMe` `invalid_credentials`. Second request blocks future work (connection disabled/unverified, destination cleared, approvals expired, queued cancelled) while status remains `sending`; first worker returns delivered `message_id=777`; result persists part 1 receipt, cancels remaining part 2, no duplicate send; restoring valid transport attempt returns cancelled without send. Unknown variant: first result `request_timeout` yields unknown with uncertainty token; second invalid credentials still blocks; duplicate attempt returns unknown no send; reconcile delivered succeeds (receipt preserved) and next attempt cancelled without send.
4. **Legacy 0013 cursor/bot upgrade** — temporary DB seeded at 0013 with high shared cursor/update `5000` and verified connection row switched to bot B; upgrade head archives old history with `legacy_bot_id NULL`, leaves live update/poll tables empty; fake bot B polling starts offset `None`, delivers lower `42` and overlapping `5000` each once for B, second poll advances to 5001 without duplicate; legacy record remains visible via update history union. Also tested already-upgraded 0014 DB with guessed live rows/cursor: forward 0015 archives them with recorded bot id and clears live state.

## Architecture and boundaries (second correction additions)

- `nexus/locks.py`: workspace-scoped single-host OS file lock (`NEXUS_DISPATCH_LOCK_DIR`, default `<temp>/nexus-dispatch-locks`; msvcrt Windows/fcntl POSIX) plus PostgreSQL advisory lock (`nexus:telegram-dispatch:<workspace>`). Attempts hold both across final authorization/claim, fence, transport call, outcome commit and continuation; competing lifecycle/approval/source/inbox/reconcile/recovery operations use nonblocking try-locks and fail closed `409 delivery_in_progress` or skip recovery while active. PostgreSQL session loss while the live worker process remains does not release the OS file lock; actual process death releases both file and PG session locks. `try_lock` also treats unexpired `sending` lease as in-flight. No DB transaction is held across HTTP; work transactions remain short.
- Durable ownership remains delivery row `status='sending'`, `attempt_token`, `lease_until`, per-part statuses and uncertainty tokens. Single-host deployment limit: all dispatch/recovery must share the lock directory/filesystem namespace; multi-host coordination is unsupported/unverified. Lease-expiry recovery acquires the OS+DB locks only when no live sender process holds them, marks in-flight part unknown or pre-send ready; stale worker token checks remain.
- Invalid credentials in a competing attempt calls fail-closed connection transition without touching active `sending` rows/tokens; queued ready/retryable cancel, approvals expire, destination clears, verified flag clears; active worker receipt persists; connection error writes only when connection still enabled so fail-closed reason remains.
- Migration 0014 now creates `telegram_updates_legacy` and `telegram_poll_state_legacy`, moves unverifiable 0013 history there with `legacy_bot_id NULL`, clears live tables before adding bot-partitioned PKs. Forward migration 0015 archives/clears existing live 0014 update/cursor state (with recorded bot id) for already-upgraded DBs; API update history lists live `source='live'` and archive `source='legacy'`. Schema version `0015`.

## Correction pass — red then green evidence

Regression tests were added first in `integration/test_telegram_review.py` and executed against baseline `f6c990a` (with existing `FakeClient`, isolated PostgreSQL, fake Telegram only). Baseline was red as expected:

- Reconcile authorization test failed with missing `uncertainty_id` and lacked run authorization; baseline could return part text after source denial.
- Receipt/uncertainty test failed on missing per-part uncertainty token; baseline replay could clear a newer unknown and resend a third time.
- Bot-change test failed because a new token's bot B delivered the old approval (`bot_b.sends` contained the old message).
- Preparation-revoke test failed because the paused transport factory occurred after claim; baseline delivered after revoke returned `revoked`.
- Lease-expiry fence test failed with missing dispatch fence.
- Revoke -> verify expected verified disabled state failed (`revoked` retained).
- Webhook/cursor test failed because webhook events populated the workspace polling watermark; later bot-partitioning test failed because bot B inherited bot A's offset `501` instead of starting fresh.
- Approval constraint test failed because baseline CHECK accepted partial-NULL combinations.
- Upgrade test failed under baseline schema lacking bot-partitioned columns/tokens.

After fixes all 12 new regression tests pass (the restart-same-bot test was green at baseline and guards the required same-DB/chat restart behavior):

1. Reconcile and attempt replay authorize the run under source/inbox locks before mutation or returning records; denial returns 403 with no part text and leaves delivery status/parts/events unchanged; denied reconcile leaves no command receipt.
2. Delivery-scoped command receipts (`delivery-attempt:{id}`, `delivery-reconcile:{id}`) store only `{"id": delivery_id}` and commit atomically with claims/decisions. Reconcile requires `part_index` and opaque `uncertainty_id`; stale token/part and wrong part rejected 409 `stale_uncertainty`; replay of old reconcile key does not clear newer unknown; replay of old attempt key does not send.
3. Multipart unknown carries per-part token; wrong part index rejected; correct delivered decision preserves earlier message receipt.
4. Replacing token with bot B fails closed with `bot_identity_mismatch`: zero sends, delivery cancelled, connection unverified/disabled, destination cleared, old approval expired, early enable rejected `verification_required`; verify then explicit enable then fresh approval delivers only through bot B.
5. Restart with same DB, token identity and chat continues with fake bot A (no re-verify needed) and sends once.
6. Revoke while transport factory is paused before final authorization: revoke returns revoked, attempt returns cancelled and sends zero messages.
7. Paused worker after claim with expired lease: recovery marks unknown with uncertainty token; stale dispatch fence stops before send.
8. Revoke -> verify yields verified disabled -> enable -> old approval cannot send new message; fresh approval sends once.
9. Webhook updates 200 then 150 out-of-order are processed; webhook leaves poll cursor empty; while polling enabled webhook returns 409; polling with updates 140/150/160 starts offset None, dedups 150, cursor becomes 160; webhook 170 doesn't move cursor; polling resumes at 161 and processes 155/new/180 ensuring no skipped pending event.
10. Two verified bots with overlapping update IDs keep separate dedup rows and cursors; bot B starts offset None not bot A's offset; after simulated 8-day inactivity with high cursor, cursor resets, next poll starts offset None and accepts lower ID 42.
11. All partial-null approval channel combinations rejected by DB constraint; all-null simulation and complete Telegram binding accepted.
12. Upgrade from temporary 0013 database preserves connection/update/poll/approval/delivery/part history, backfills bot ids/timestamp/unknown uncertainty token, and new DB check rejects partial-null update.

## Architecture and boundaries (corrected)

- Server environment configuration names only; bot token and webhook secret are never stored in DB, response bodies, receipts, events, templates or logs. Runtime `getMe` identity must match stored verified bot id/username before dispatch and during polling; invalid credentials/mismatch fails closed and requires verify + explicit enable; no token-derived value stored.
- Approval hash binds provider, destination, connection generation, version, run, item, grant, recipient and text. Migration `0014` fixes the channel check to require non-null provider in live branch and rejects all partial-null combinations; preserves 0013 rows via forward migration.
- Reconcile and replay authorize run under consistent source/inbox locks before mutation/return. Attempt/reconcile receipts scoped to delivery; receipt body contains only delivery id. Reconcile decisions bound to opaque per-part `uncertainty_id` + `part_index`; stale/conflicting decisions rejected; replays never advance newer attempts.
- Dispatch order: prepare Telegram client and verify bot identity before final authorization; claim transaction locks source/inbox/connection/delivery and persists scoped receipt + `sending`; final short fence rechecks token/live lease/part/identity/connection/approval/grant before transport; multi-part continues under same token with revalidation; revocation/disable/approval changes cancel pending work, keep delivered part receipts, stop remaining parts; stale lease recovery marks unknown when part in flight; `_finish` fences by token.
- Update dedup PK and poll cursor PK include verified `bot_id`; webhook requires verified connection bot identity, validates secret/64 KiB/update validation, and does not move poll cursor; one active input mode enforced (polling rejects webhook 409; polling refuses when webhook configured); polling tracks `last_update_at` and resets offset after ≥7 days inactivity so lower randomized IDs are not skipped.
- UI shows actual current delivery state, history error + Retry/Reload, hides primary Send once current delivery exists or history is not ready, displays exact uncertain part text/index/token for reconciliation, disables early retries, exposes only valid actions. Revoked/verified-disabled guidance supports Verify -> Enable -> fresh approval flow.
- Telegram `sendMessage` still has no exactly-once guarantee; unknown requires reconciliation. No automatic recurring real delivery.

## Results (correction pass)

- `uv run --locked python -m ruff format --check nexus migrations tests integration scripts`: passed.
- `uv run --locked python -m ruff check nexus migrations tests integration scripts`: passed.
- `uv run --locked python -m mypy nexus tests scripts migrations integration`: passed on 95 files.
- `uv run --locked python -m pytest`: 167 Python unit tests passed.
- `uv run --locked python -m pytest integration`: 153 PostgreSQL integration tests passed (17 original N16 + 21 review regression tests incl 2 new third-correction tests; 115 existing baseline preserved).
- `npm --prefix web run build`: TypeScript + Vite production build passed (existing third-party directive/bundle-size warnings only).
- `npm --prefix web test`: 17 web unit tests passed.
- `uv run --locked python scripts/check_editor.py`: clean API image build passed; 15 Playwright/Edge cases passed including 4 Telegram UI scenarios (unchanged this pass).
- `uv run --locked python scripts/check.py`: passed (Ruff, mypy on 95 files, 167 Python unit tests).
- `uv run --locked python scripts/check.py --compose`: passed (Ruff, mypy on 95 files, 167 unit tests, 153 PostgreSQL integration tests, clean API and demo Docker image builds, both Compose config checks, matching local/Compose JSON at two dates, restart/sources/daily/schedule/knowledge/agent demos; disposable stacks removed; live delivery/polling disabled, fake tests only).
- Migration compatibility: isolated temporary DBs tested 0013 -> 0015 archive/clear behavior and 0014 -> 0015 cleanup for already-upgraded DBs; empty downgrade conftest path verified within integration suite; no personal volumes touched.

## Historical live verification (pre-correction `f6c990a`, preserved distinction)

The earlier live check was on initial N16 code before this review correction and is historical only; correction-pass rules explicitly forbade real bot access, messages, credentials, or real chat tests. Recorded then:

- Bot verified `@nexusgithub_bot`; no webhook configured.
- Owner sent `/start` and explicitly confirmed one synthetic message to chat redacted `***4566`.
- Disposable Compose stack accepted real polling `/start`, delivered synthetic Daily Briefing (Telegram `message_id=2`), duplicate API submissions kept one receipt, disable cancelled queued second delivery while preserving history/Inbox.
- Local webhook verified wrong secret 401 / duplicate 200 under then-current polling-enabled setup; new one-mode enforcement intentionally changes that combination (webhook rejected 409 while polling enabled).

Correction-pass fixes are verified only with deterministic fake transports; current code has not been re-tested against real Telegram.

## Limits and unverified areas

- Independent Codex re-review pending; owner practice/pilot/N17 pending.
- Corrected code not re-tested against real Telegram bot or public HTTPS webhook; no tunnel/public infrastructure created.
- Real destructive/ambiguous scenarios only fake transport; no excessive Telegram traffic.
- Single workspace, one connection, plain text, explicit retry only; no background auto-retry/unattended recurring real send.
- Personal Compose stack not running/migrated here; 0013->0014 upgrade proven on synthetic isolated PostgreSQL; 0014 applies automatically on owner's next API start.
