# N16 local verification

Baseline `c6f2451`. Reviewed N16 commit `f6c990a` received an independent Codex review with nine findings. This correction pass fixed all findings and added permanent regression coverage; independent re-review has not run yet.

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
- `uv run --locked python -m mypy nexus tests scripts migrations integration`: passed on 93 files.
- `uv run --locked python -m pytest`: 167 Python unit tests passed.
- `uv run --locked python -m pytest integration`: 144 PostgreSQL integration tests passed (17 original N16 + 12 review regression tests added; 115 existing baseline preserved).
- `npm --prefix web run build`: TypeScript + Vite production build passed (existing third-party directive/bundle-size warnings only).
- `npm --prefix web test`: 17 web unit tests passed.
- `uv run --locked python scripts/check_editor.py`: clean API image build passed; 15 Playwright/Edge cases passed including 4 Telegram UI scenarios (connection/channel binding; history error + lost response terminal; retryable retry terminal; exact uncertain part + stale reconciliation).
- `uv run --locked python scripts/check.py`: passed (Ruff, mypy on 93 files, 167 Python unit tests).
- `uv run --locked python scripts/check.py --compose`: passed (Ruff, mypy, 167 unit tests, 144 PostgreSQL integration tests, clean API and demo Docker image builds, both Compose config checks, matching local/Compose JSON at two dates, restart/sources/daily/schedule/knowledge/agent demos; disposable stacks removed; live delivery and polling disabled, no real Telegram messages).
- Migration compatibility: isolated temporary database upgraded 0013 -> head preserving history and backfills verified by integration test; downgrade guards tested. No personal volumes touched.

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
