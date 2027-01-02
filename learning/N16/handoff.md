# N16 handoff — External integrations (Telegram) — second review correction

## 1. Base commit and local commits

- Original module base: `c6f2451b7a27cdcaf9a0552e2f6f42418d6fd17a` (N15).
- First reviewed implementation: `f6c990a28d0a44ba0d776c2130b03e18ae282ce9` (failed first review).
- First correction: `6d8646798311ce8c0b6cabf59dc8d4b3fdc0b158` plus handoff `d95177c2d0a963272a14a6b0b3b27796533dfe66` (failed second review with three findings).
- Second correction implementation commit: `74370ef6746256968a0ba7177170091bc6052b65` (range `d95177c2d0a963272a14a6b0b3b27796533dfe66..74370ef6746256968a0ba7177170091bc6052b65`).
- This updated handoff is committed immediately after the correction implementation commit. Branch `agent/codex-nexus` HEAD is the handoff-documentation commit; no push, deploy or external review was performed. Both independent review files remain untouched.

## 2. Implementation summary

N16 adds opt-in live Telegram delivery for an approved local Inbox item while preserving local simulation by default. Server-side environment credentials verify bot identity; explicit owner allowlist plus enable binds destination; approval payload hash binds provider/destination/connection generation. Approved plain text is split into durable parts (4096 UTF-16 units), sent one part at a time with receipts or safe failure classes, and ambiguous outcomes require reconciliation bound to an opaque per-part uncertainty token and part index. Webhook or opt-in polling share validation with per-bot dedup/cursors and one active input mode. UI exposes real state, history errors, exact uncertain part reconciliation and only valid actions.

Second correction pass addresses all three findings from the second independent review of `d95177c`:

1. **Dispatch synchronization across processes** — every live dispatch takes a PostgreSQL session advisory lock per workspace before final authorization and holds it across claim, final fence, `send_message` call and outcome commit. Competing revoke, disable, enable, verify, approval supersession, lease recovery, reconciliation and new attempt use try-lock and receive `409 delivery_in_progress` rather than racing; durable `sending` status + lease + attempt token remain visible ownership. No DB transaction is held open across HTTP; the advisory lock is session-scoped on a pooled connection, and work transactions remain short.
2. **Identity failure preserves active ownership/receipts** — a distinct attempt receiving `getMe` `invalid_credentials` fails closed by disabling the connection, expiring approvals and cancelling queued ready/retryable deliveries, but never clears/cancels an active `sending` delivery or its token. The active worker's successful provider result persists as delivered receipt; remaining pending parts are blocked/cancelled by closed connection, no duplicate send occurs. Unknown active outcome remains unknown with uncertainty token and can be reconciled; known-result connection error updates no longer overwrite the fail-closed reason when connection is disabled.
3. **Unverifiable 0013/0014 update history** — migration 0014 no longer attributes old update IDs or shared webhook/poll cursor to the current configured bot: it archives them into separate `telegram_updates_legacy` and `telegram_poll_state_legacy` tables and clears live state before partitioning. Forward migration 0015 safely handles already-upgraded 0014 databases by archiving/clearing all existing live update/cursor rows too (no provenance available), preserving history in legacy tables and starting verified polling with no guessed offset. History API lists live + legacy records with source tag.

## 3. Architecture decisions and rationale

- Keep existing local simulation and `/simulate`; Telegram live delivery is separate durable model/endpoints. Approval payload hash covers provider, destination, generation, version, run, item, grant, recipient and exact text; migration 0014 tightened CHECK to explicit non-null live provider.
- Credentials and webhook secret never enter DB, responses, receipts, events, templates or logs. Runtime `getMe` identity is compared to stored verified bot id/username in preparation/claim/fence and polling; mismatch/invalid credentials fail closed and require verify then explicit enable.
- Dispatch ownership: `nexus/locks.py` defines workspace-scoped `hashtextextended` advisory lock (`nexus:telegram-dispatch:<workspace>`). Attempt path: replay check -> prepare client/getMe -> acquire session try-lock (else 409 `delivery_in_progress`) -> `_claim` (short tx writes scoped attempt receipt + sends) -> `_fence` (short tx rechecks token/lease/identity/connection/approval/grants) -> transport call -> `_finish` short tx -> continuation under same lock. Revoke/disable/enable/verify, approval creation/transition for Telegram approvals, source revocation, inbox deletion, reconcile and lease recovery use transaction try-lock and fail 409/skip when workspace dispatch is active. `locks.try_lock` additionally treats an unexpired `sending` lease row as in-flight even if a session lock connection is lost. Recovery checks due work before taking lock so idle background loops do not cause false conflicts.
- Durable delivery row remains source of truth: `sending`, `attempt_token`, `lease_until`, per-part statuses and uncertainty tokens. Long HTTP calls happen outside DB transactions, under the session advisory lock only; other processes observe in-flight via try-lock conflict and visible `sending` state.
- Idempotency receipts: delivery-scoped operations (`delivery-attempt:{id}`, `delivery-reconcile:{id}`) store only `{"id": delivery_id}`; replays authorize run under source locks and return current state without advancing newer attempts. Reconcile requires `part_index` + opaque `uncertainty_id` each time part enters `unknown` (timeout/5xx/invalid response or interrupted recovery); stale/conflicting decisions 409.
- Failure classes: 429 retryable with `retry_after`; pre-send connect failures retryable; 4xx permanent; post-transmission timeouts/5xx/invalid response unknown; unknown requires reconciliation; no automatic resend/unattended recurring real delivery.
- Incoming: updates/polling partitioned by verified bot identity; webhook requires verified bot id and rejects while polling mode active; webhook never advances poll cursor; polling requires matching active `getMe` identity and refuses configured webhook; cursor resets after ≥7 days no update so randomized lower IDs are not skipped. Legacy unverifiable updates/cursor live separately in archive tables and remain available through `GET /integrations/telegram/updates` with `source="legacy"`.

## 4. Changed files grouped by responsibility

Backend:
- `nexus/locks.py` (new) — workspace session/transaction advisory try-locks + durable in-flight `sending` check; 409 `delivery_in_progress`.
- `nexus/deliveries.py` — session dispatch lock around claim/fence/send/finish/continuation; prepare-before-lock identity; invalid-credentials fail-closed preserving active send; reconcile lock; recovery lock/skip; connection last-error updates only while enabled; scoped receipts/uncertainty logic preserved.
- `nexus/telegram.py` — require dispatch lock in verify/enable/disable/revoke; fail-closed connection without cancelling sending; legacy+live update history union; existing bot partition/mode/resets preserved.
- `nexus/approvals.py` — dispatch try-lock for Telegram approval creation/supersession and decisions.
- `nexus/sources.py`, `nexus/inbox.py` — dispatch try-lock before source revocation / inbox deletion cascades.
- `nexus/api.py` — webhook verified identity/mode checks from prior pass preserved.
- `nexus/database.py` — schema version `0015`.

Migrations:
- `migrations/versions/0014_integration_fixes.py` — strict approval channel constraint, legacy archive tables populated from 0013 updates/cursor (no guessed bot attribution), bot-partitioned live tables, uncertainty tokens; guarded downgrade.
- `migrations/versions/0015_legacy_update_reset.py` (new) — idempotent creation of legacy tables and archival/clearing of existing 0014 live update/cursor rows from already-upgraded DBs; downgrade no-op preserving archive/history.

Frontend:
- `web/src/contracts.ts`, `web/src/api.ts`, `web/src/InboxApproval.tsx`, `web/src/run-inspector.css` — unchanged from first correction except shared types/status; real state/history errors/exact uncertain part/actions preserved.

Tests:
- `integration/test_telegram_review.py` — now 19 regression tests including 7 new for second review: post-fence revoke/disable/supersession/new-attempt in-flight conflicts; post-fence expired lease recovery skip + reconcile/new-key conflicts then one send; worker-loss recovery; invalid-credentials during active send (delivered and unknown variants); 0013 high shared cursor ignored for verified bot with lower+overlapping IDs processed once and legacy history available; 0014 already-upgraded live rows/cursor archived/cleared by 0015; plus prior 12 findings tests updated for archive semantics.
- `integration/test_telegram.py` — 17 N16 integration tests preserved updated for new schema/contracts.
- `tests/test_telegram.py` — 16 unit tests preserved.
- `web/tests/telegram.spec.ts` — 4 mocked browser scenarios preserved.

Docs/config:
- `README.md`, `README.ru.md`, `DECISIONS.md`, `learning/N16/index.md`, `learning/N16/review.md`, `learning/N16/handoff.md`; `compose.yaml` env forwarding unchanged.

Ignored local artifacts remain outside git: `.local/telegram.env`, `.local/live_verify.py`, `web/dist`, `web/node_modules`, caches. No credential values in tracked files.

## 5. Database schema changes and migrations

- `0013`: connection/delivery/parts/events/Telegram update/polling tables + approval channel columns.
- `0014` (revised before this commit; already-upgraded old 0014 handled by 0015):
  - Validates existing approval channel data and adds strict `approvals_channel_check` (all-null OR non-null provider='telegram' + destination + positive generation; partial NULL rejected).
  - Creates `telegram_updates_legacy` and `telegram_poll_state_legacy`; copies all existing 0013 updates/cursor there with `legacy_bot_id NULL`; clears live tables; no attribution to configured bot.
  - Adds NOT NULL `bot_id` to live updates/polling, `last_update_at` to polling; PK `(workspace,bot_id,update_id)` and `(workspace,bot_id)`.
  - Adds `uncertainty_id uuid` to parts, backfills existing unknown parts, adds `(status='unknown') = (uncertainty_id IS NOT NULL)` check.
- `0015` (new forward for already-upgraded 0014):
  - Ensures legacy tables exist, copies all current live `telegram_updates` (`legacy_bot_id=bot_id`) and `telegram_poll_state` into legacy tables, deletes live rows/cursor. Fresh 0013->new 0014->0015 already archived in 0014, so 0015 is no-op on live; old 0014 DBs get all ambiguous attribution safely archived/cleared. Downgrade no-op; 0014 downgrade guards legacy/uncertain/live state.
- Upgrade 0013 -> head tested on isolated temporary PostgreSQL with old update/cursor plus verified bot B; poll starts offset None, lower pending and overlapping IDs processed once each, legacy old record available. Upgrade 0014 -> head tested with injected live A/B-attributed rows/cursor; 0015 archives/clears. `SCHEMA = "0015"`.

## 6. New/changed API endpoints and contracts

- `GET /integrations/telegram/status` → safe state incl. `input_mode`; credentials never returned.
- `POST /integrations/telegram/verify|enable|disable|revoke` → dispatch try-lock; 409 `delivery_in_progress` if a live dispatch is committed/in flight; verify-after-revoke yields verified disabled requiring explicit enable + fresh approval.
- `GET /integrations/telegram/updates` → live + legacy archive rows with `source`; safe metadata only.
- `POST /integrations/telegram/webhook` → secret, 64 KiB, verified bot id required, 409 while polling mode active, per-bot dedup, no poll cursor movement.
- `GET /inbox/{run}/{node}/deliveries`, `GET /deliveries/{id}` → authorized history incl. per-part `uncertainty_id`.
- `POST /approvals/{approval_id}/deliveries` → single logical delivery per approval; receipt ID only.
- `POST /deliveries/{delivery_id}/attempt` → session dispatch lock; conflict 409 `delivery_in_progress`; replay key returns current authorized record without advancing; invalid credentials second attempt returns current record (active sending remains visible) while blocking future work.
- `POST /deliveries/{delivery_id}/reconcile` body `{idempotency_key,outcome,part_index,uncertainty_id,provider_message_id?}` → run authorization under source locks, dispatch try-lock conflict 409, exact part/token validation, stale/conflict 409, receipt ID only.
- Existing decision route is `POST /approvals/{approval_id}/decision`; `/simulate` local-only.

## 7. Telegram configuration variable names only

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_ALLOWED_CHAT_ID`
- `TELEGRAM_WEBHOOK_SECRET`
- `TELEGRAM_DELIVERY_ENABLED`
- `TELEGRAM_POLLING_ENABLED`

No values committed/echoed. Compose forwards from shell/`--env-file`; defaults disable live delivery and polling.

## 8. Approval and authorization behavior

- Source-run locks (`approvals.lock_item`/`Sources.authorize_run`) precede delivery create/attempt/reconcile and replay result; denial returns no part text and leaves delivery status/parts/events unchanged.
- Extended approval hash binds provider/destination/generation/version/run/item/grant/recipient/text; changing content/recipient/connection invalidates prior authorization. Migration 0014 strict channel check rejects every partial-NULL combination.
- Runtime `getMe` identity must match verified bot id/username before dispatch and polling; mismatch/invalid credentials fail closed for future work while preserving ownership/receipts of already active sends; verify + explicit enable + fresh approval required afterward.
- Incoming updates never bind destination; webhook requires verified bot identity/mode; legacy unverified history is archival only and cannot suppress current verified polling.
- Revoke/disable preserve historical Inbox/delivery records; exports contain no credentials/bindings and imports need local connection.

## 9. Idempotency, concurrency and recovery guarantees

- One logical delivery per approval/provider (unique + locked approval); command receipts scoped to delivery, ID-only, atomic with claim/decision.
- Dispatch serialized per workspace via PostgreSQL advisory session lock held from before final authorization through transport call and outcome commit; competing operations get 409 `delivery_in_progress`; durable sending/lease/attempt_token visible. No DB transaction across HTTP. Worker loss/connection drop releases lock automatically; recovery acquires transaction try-lock only for expired due rows and marks unknown/ready appropriately; stale workers cannot send/overwrite due token/lease fences.
- Reconcile bound to exact part_index + opaque uncertainty_id; stale/wrong token/part/fresh-key 409 with zero mutation; same-key replay returns current authorized state without clearing newer unknown or resending; conflict key 409.
- Multi-part continuation preserves delivered receipts, stops remaining on closed connection/approval invalidation; crash between parts recovers to ready while earlier receipt preserved; explicit fresh key continues.
- Invalid-credentials second request blocks future work (connection unverified/disabled, destination cleared, approvals expired, queued ready/retryable cancelled) but preserves active sending row/token; successful provider result persists receipt; remaining pending parts blocked; unknown stays ambiguous/reconcilable.
- Telegram `sendMessage` still has no exactly-once guarantee; ambiguous outcomes explicitly reconciled.

## 10. Known limitations and ambiguous delivery scenarios

- No real Telegram access/messages in either correction pass; all corrected behavior tested with fake transport and disposable PostgreSQL only. Historical live evidence belongs to `f6c990a` only.
- Competing operations choose explicit in-flight 409 instead of blocking/waiting; caller retries after in-flight resolution. Workspace-scoped lock means one live Telegram dispatch at a time and briefly conflicts with unrelated source deletion/approval supersession in same workspace while dispatch active (safe serialization).
- Public HTTPS webhook/tunnel not tested; local webhook behavior verified by tests; real incoming originally verified via polling on f6c990a.
- Single workspace, one connection, plain text, explicit retry only; no background retry loop or unattended recurring real sends.
- Legacy update/cursor archive from 0013/0014 is unverifiable by provenance; live dedup/cursor reset means recent pending updates may be re-observed as metadata once, with no external side effect. Personal stack not running/migrated here; migrations apply next API start on owner's installation.
- Independent re-review, owner practice, personal pilot and N17 pending. No push/deploy.

## 11. Exact verification commands and test counts

Run with live delivery and polling disabled for checks; fake Telegram only.

- `uv run --locked python -m ruff format --check nexus migrations tests integration scripts` — passed.
- `uv run --locked python -m ruff check nexus migrations tests integration scripts` — passed.
- `uv run --locked python -m mypy nexus tests scripts migrations integration` — passed, 95 files.
- `uv run --locked python -m pytest` — 167 Python unit tests passed.
- `uv run --locked python -m pytest integration` — 151 PostgreSQL integration tests passed (17 original N16 + 19 review regression + 115 existing baseline).
- `npm --prefix web run build` — TypeScript + Vite passed (existing third-party warnings only).
- `npm --prefix web test` — 17 web unit tests passed.
- `uv run --locked python scripts/check_editor.py` — clean API image build and 15 Playwright/Edge cases passed.
- `uv run --locked python scripts/check.py` — passed: Ruff, mypy on 95 files, 167 Python unit tests.
- `uv run --locked python scripts/check.py --compose` — passed: Ruff, mypy on 95 files, 167 unit, 151 PostgreSQL integration, clean API and demo Docker image builds, both Compose config checks, matching local/Compose JSON at two dates, restart/sources/daily/schedule/knowledge/agent demos; disposable stacks removed; live delivery/polling disabled, fake tests only.

Interleavings covered deterministically: revoke/disable/supersession/new attempt during post-fence paused dispatch return in-flight and zero sends; expired lease + recover_stale returns 0 while dispatch active, reconcile/new attempt conflict, release yields exactly one send; real worker loss with no lock recovers unknown → not_delivered → new key one send; invalid credentials during active send preserves delivered receipt/unknown token, blocks pending parts, no duplicate; 0013 old high cursor ignored for verified bot; 0014 already-upgraded live rows/cursor archived by 0015.

## 12. Real Telegram verification evidence (historical, safely redacted)

From initial `f6c990a` only, before corrections and with no real bot access during either correction:

- `@nexusgithub_bot` verified via `getMe` (`id 9071958699`), no webhook.
- Owner sent `/start` and explicitly allowed one synthetic message to redacted chat `***4566`.
- Disposable Compose: real local polling consumed `/start` (`update_id 508952796`); approved synthetic Daily Briefing delivered `message_id=2`, attempts 1, HTTP 200; duplicate submissions one receipt; disable cancelled queued second delivery `connection_disabled`; history/Inbox remained.
- Corrected code (`6d86467`/`d95177c`/this commit) never touched real Telegram; verified only with fakes.

## 13. UI references

- `web/src/InboxApproval.tsx` and tests as first correction: Telegram connection/rebind guidance, channel binding, real current delivery state in metadata, history error/Retry/Reload, hidden primary Send when delivery exists or history not loaded, exact uncertain part text/index/token with Mark delivered/Confirm not delivered, retry only when due, terminal actions removed.
- `web/tests/telegram.spec.ts` — 4 mocked browser cases; existing 11 cases preserved.

## 14. Outstanding blockers and unverified assumptions

- Independent Codex re-review of this correction commit pending.
- Corrected code not re-tested with real Telegram bot or public HTTPS webhook; historical live evidence only `f6c990a`.
- Real destructive/ambiguous/multipart scenarios only fake transport.
- Personal stack migration 0014/0015 not executed on live personal volume (no stack running); isolated 0013→0015 and 0014→0015 upgrade tests passed.
- Owner practice, personal pilot, N17, earlier N10 findings remain open.

## 15. Recommended areas for independent Codex review

1. Advisory lock ordering/ownership across attempt, revoke/disable/verify/enable, approvals supersession, source revoke/inbox delete, reconcile and recovery; durable in-flight fallback check.
2. Session lock lifetime/leak behavior on exception/process loss, connection pool interaction, no open DB transaction across HTTP.
3. Active-send preservation and receipt/reconciliation behavior when concurrent request fails `getMe`/invalid credentials, including multi-part pending parts.
4. Migration 0014/0015 archive semantics for fresh 0013 upgrades and already-upgraded 0014 databases, history API union, downgrade guards.
5. Existing idempotency/uncertainty and UI guarantees preserved after dispatch-lock changes.

## 16. Reproducible manual acceptance procedure (personal vs disposable)

### Personal installation (preserve volumes/data)

- `compose.yaml` declares project name `nexus-personal`. Never use `down -v`, `--rmi`, volume removal or DB resets on this path; back up first; stop writers for schema maintenance.
- `docker compose -f compose.yaml -f compose.editor.yaml --profile api up --build --wait api` (add `--env-file .local/telegram.env` only if opting into real Telegram). API applies migrations through `0015`; verify existing workflows/Inbox history remain. Stop with `docker compose -f compose.yaml -f compose.editor.yaml --profile api stop` (no `-v`).
- Live Telegram needs verify -> enable -> fresh approval; revoked/bot-change requires verify again then explicit enable and fresh approval.

### Disposable verification installation (unique explicit project)

```powershell
$project = "nexus-n16-" + ([guid]::NewGuid().ToString("N").Substring(0,10))
try {
  docker compose -p $project -f compose.yaml -f compose.editor.yaml -f scripts/daily.compose.yaml --profile api up --build --wait api
  $address = (docker compose -p $project -f compose.yaml -f compose.editor.yaml -f scripts/daily.compose.yaml --profile api port api 3730).Trim()
  # Manual UI checks at http://$address/editor/ (loopback only)
} finally {
  docker compose -p $project -f compose.yaml -f compose.editor.yaml -f scripts/daily.compose.yaml --profile api down -v --rmi local
}
```

Every disposable command includes `-p $project` including port discovery/cleanup. Add `--env-file .local/telegram.env` only for owner-authorized live testing; never print credentials. Expected: verify -> enable -> approve synthetic Telegram proposal -> send once/receipt; duplicate/competing operations while dispatch in-flight return 409 and never duplicate; disable/revoke cancels queued work and preserves history; after revoke verify->enable needs fresh approval; stale uncertainty decision 409 without state change. Keep destructive/ambiguous scenarios in fake-transport tests, not repeated real chat messages.
