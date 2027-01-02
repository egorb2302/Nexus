# N16 handoff — External integrations (Telegram) — post-review correction

## 1. Base commit and local commits

- Original module base: `c6f2451b7a27cdcaf9a0552e2f6f42418d6fd17a` (N15).
- Reviewed implementation commit: `f6c990a28d0a44ba0d776c2130b03e18ae282ce9` (N16 initial handoff; independent review requested changes).
- Correction implementation commit: `6d8646798311ce8c0b6cabf59dc8d4b3fdc0b158` (range `f6c990a28d0a44ba0d776c2130b03e18ae282ce9..6d8646798311ce8c0b6cabf59dc8d4b3fdc0b158`).
- This updated handoff file is committed immediately after the correction implementation commit as a handoff-documentation commit. Branch `agent/codex-nexus` HEAD is that handoff commit; no push, deploy or external review was performed.

## 2. Implementation summary

N16 adds opt-in live Telegram delivery for an already approved local Inbox item without changing default local simulation. Server-side environment configuration verifies the bot, an explicit chat allowlist plus owner enable binds a destination, and N12 approvals bind provider/destination/connection generation into their payload hash. Approved text is split into durable parts (limit 4096 UTF-16 code units), sent as plain text one part at a time, and recorded with receipts or safe failure classes. Unknown outcomes require explicit reconciliation bound to one opaque per-part uncertainty revision. Incoming updates use a secret-protected webhook or opt-in local polling with one active input mode, per-bot dedup/cursors and no cursor movement from webhook events. The editor shows real delivery state, history errors, exact uncertain parts and only valid send/retry/reconcile actions.

This correction pass addresses all nine findings from the independent review of `f6c990a`:

1. Reconcile and replay authorize the run under source/inbox locks before any mutation or returned body; denial preserves delivery state and command receipts contain no message text.
2. Attempt and reconcile use delivery-scoped command receipts committed atomically with claims/decisions; reconcile binds to `part_index` plus opaque `uncertainty_id`; stale/conflicting decisions are rejected; replays cannot advance newer attempts.
3. Active bot credentials are checked against the verified bot identity before dispatch and in polling; mismatch fails closed, clears the verified binding, expires approvals/cancels queued work and requires verify plus explicit enable.
4. Transport client preparation happens before final authorization; claim/continuation/final-fence revalidate connection, generation, approval, allowlist, source grants and lease; stale workers are fenced; already delivered part receipts are preserved while remaining parts stop after revocation.
5. Manual procedures split personal and disposable Compose projects; every disposable command uses a unique explicit `-p` project; destructive cleanup only exists in the disposable path.
6. Update deduplication and polling cursors are partitioned by verified bot identity; webhook events never advance polling watermarks; week-inactivity cursor reset handles randomized lower IDs; one active input mode is enforced.
7. Verify after revoke produces a verified disabled state for explicit enable/rebind and fresh approval; UI exposes Verify then Enable and revoked guidance.
8. UI surfaces delivery-history failures with reload, hides the primary send button once a current delivery exists (including delivered/permanent/unknown), shows the exact uncertain part/token for reconciliation, disables early retry and expands browser coverage.
9. Forward migration `0014` fixes the approval all-or-null constraint with a strict non-null provider in the live branch, partitions Telegram updates/polling by bot id and adds per-part uncertainty ids while preserving 0013 history.

## 3. Architecture decisions and rationale

- Keep existing local simulation and `/simulate`; live Telegram has separate durable tables/endpoints. A Telegram-bound approval rejects simulation; a simulation approval rejects live delivery.
- Never store credentials or webhook secrets in PostgreSQL, API responses, command receipts, events, templates or logs. Runtime identity is checked with `getMe` using the active environment token and compared with stored non-secret bot id/username; no token-derived value is persisted.
- Approval payload hash covers provider, destination, generation, version, run, item, grant, recipient and exact text. Forward migration 0014 enforces explicit non-null live provider so partial NULL channel rows cannot bypass checks.
- Delivery command receipts live in `commands` with delivery-scoped operation names and response payload `{"id": delivery_id}` only; message text stays only in delivery parts (authorized for read) and approval content. Reconcile/attempt replays still authorize the run before returning current state.
- Reconcile binds to delivery + `part_index` + `uncertainty_id` (new UUID each time a part enters `unknown` from send timeout, 5xx, crash recovery or interrupted lease). Old tokens fail with 409 `stale_uncertainty`; same-key replays return current authorized record without mutation.
- Dispatch sequence: check replay receipt/authorize -> prepare Telegram client and verify active bot identity before final authorization -> claim transaction (locks source/inbox, connection, delivery; writes scoped receipt and `sending`) -> final short fence revalidation (token, live lease, part, identity, connection, approval, source grants) -> transport call -> commit outcome; multi-part continuation reuses the token and revalidates before each next part. Revoke/disable/approval changes cancel pending parts and fence in-flight claims; transmitted receipts are never overwritten by recovery.
- Failure classes unchanged: 429 retryable with `retry_after`; pre-send connect failures retryable; 4xx/401 permanent with safe codes; post-transmission timeout/5xx/invalid response `unknown`. No automatic resend of unknown and no unattended recurring real sends.
- Webhook/polling share validation/processor; `telegram_updates` PK and `telegram_poll_state` PK include bot id. Webhook requires verified connection bot identity and is rejected 409 while polling mode is active. Polling requires active `getMe` identity matching verified connection and refuses configured webhook. Polling updates cursor only from `getUpdates` responses, resets after ≥7 days without an update, and never from webhook processing.

## 4. Changed files grouped by responsibility

Backend:
- `nexus/telegram.py` — bot-partitioned update/poll state, one-mode enforcement, runtime bot identity checks, fail-closed connection invalidation, verified rebind transition, webhook-safe logging.
- `nexus/deliveries.py` — scoped receipts, uncertainty revision/part binding, source-locked reconcile, runtime identity and dispatch fence, prepare-before-authorize, continuation and stale-worker fencing.
- `nexus/approvals.py` — existing channel hash/generation logic; no partial-null allowance from app path.
- `nexus/api.py` — webhook mode/bot-verification checks, bot id passed to update processing.
- `nexus/database.py` — schema version `0014`.

Migration:
- `migrations/versions/0014_integration_fixes.py` — strict approval channel check, bot-id partitioning/backfill for updates and polling, `last_update_at`, per-part `uncertainty_id` with unknown backfill and constraint; safe downgrade guards.

Frontend:
- `web/src/contracts.ts` — bot id in update/status? (`input_mode` status), part `uncertainty_id`.
- `web/src/api.ts` — reconcile body includes `part_index` and `uncertainty_id`.
- `web/src/InboxApproval.tsx` — delivery history readiness/error handling, hidden terminal send action, real current-delivery state, exact uncertain part/token display with per-part reconcile, retry availability timing, rebind guidance.
- `web/src/run-inspector.css` — existing panel styling; uncertain part uses existing pre style.

Tests:
- `integration/test_telegram_review.py` — 12 permanent regression tests for review findings: reconcile denial unchanged, scoped receipts/uncertainty/part/multipart, bot change fail-closed and fresh approval, restart same bot/chat, revoke during preparation, paused worker lease expiry fence, revoke-verify-enable fresh approval, webhook/polling cursor isolation and one mode, bot cursor partition and week inactivity, all partial-null constraint combinations, real upgrade from 0013 preserving history/backfill, migration compatibility.
- `integration/test_telegram.py` — updated existing N16 integration cases for bot-partitioned state, verified webhook identity, and new reconcile contracts; command receipt cleanup per test.
- `web/tests/telegram.spec.ts` — 4 browser cases: connection/channel binding; history error + lost send response + terminal hide; retryable retry + terminal; exact uncertain part/stale reconciliation/terminal.
- `tests/test_telegram.py` — 16 unit tests preserved.

Docs/config:
- `README.md`, `README.ru.md`, `DECISIONS.md`, `compose.yaml`, `learning/N16/index.md`, `learning/N16/review.md`, `learning/N16/handoff.md`.

Ignored local artifacts from initial live check remain outside git: `.local/telegram.env` (credentials/settings), `.local/live_verify.py`, `web/dist`, `web/node_modules`, caches. No credential values appear in tracked files.

## 5. Database schema changes and migrations

- Migration `0013` creates integration connections, deliveries/parts/events, Telegram updates/polling and approval channel columns (original N16).
- Forward migration `0014_integration_fixes.py` (down `0013`):
  - Re-validates existing approvals against strict rule and replaces `approvals_channel_check`: all-null OR `provider IS NOT NULL AND provider='telegram' AND destination IS NOT NULL AND connection_generation IS NOT NULL AND connection_generation > 0`. Partial NULL channel rows are rejected (fixing SQL CHECK UNKNOWN acceptance).
  - Adds `telegram_updates.bot_id bigint NOT NULL` backfilled from connection bot id or 0 for legacy rows; replaces PK with `(workspace_id, bot_id, update_id)`.
  - Adds `telegram_poll_state.bot_id bigint NOT NULL` and `last_update_at timestamptz NOT NULL` backfilled from connection/updated_at; replaces PK with `(workspace_id, bot_id)`.
  - Adds `external_delivery_parts.uncertainty_id uuid`, backfills generated UUIDs for existing `unknown` parts, adds check `(status='unknown') = (uncertainty_id IS NOT NULL)`.
  - Upgrade preserves existing 0013 history. Downgrade refuses while updates/poll state/unknown part uncertainty tokens exist; empty downgrade restores 0013 shape.
- Upgrade from a 0013 database is covered by `test_upgrade_from_0013_preserves_history` on an isolated temporary PostgreSQL database created inside the test container; no personal volumes touched.
- API applies migrations on start; `SCHEMA = "0014"`.

## 6. New/changed API endpoints and contracts

All local-origin routes under `/api/v1`; webhook is secret-guarded and does not use local-origin dependency.

- `GET /integrations/telegram/status` → safe provider state; adds `input_mode` (`polling|webhook|disabled`), bot/destination/error fields; never returns token/secret/webhook URL.
- `POST /integrations/telegram/verify` → `getMe` + `getWebhookInfo`; identity change or verify-after-revoke resets to verified `disabled`, clears destination, increments generation and expires/cancels; 409 not configured, 502 safe failure.
- `POST /integrations/telegram/enable` → explicit owner enable; refuses revoked status until re-verified; refuses unverified/missing allowlist/switch; increments generation and cancels queued work.
- `POST /integrations/telegram/disable` / `revoke` → expire approvals, cancel ready/retryable deliveries; revoke clears destination; neither deletes Inbox/history.
- `GET /integrations/telegram/updates` → safe metadata including `bot_id`, update id/kind/status/command; no text.
- `POST /integrations/telegram/webhook` → 64 KiB body limit; requires secret; 409 while polling mode active; 503 until verified bot identity exists; durable dedup by `(workspace, bot_id, update_id)`; returns `{ok, duplicate}`; does not advance poll cursor.
- `GET /inbox/{run_id}/{node_id}/deliveries` → authorized delivery history; includes part `uncertainty_id`.
- `GET /deliveries/{delivery_id}` → authorized delivery record including parts/events.
- `POST /approvals/{approval_id}/deliveries` → creates/returns single logical delivery; command receipt stores ID only.
- `POST /deliveries/{delivery_id}/attempt` `{idempotency_key}` → delivery-scoped receipt; prepares client, final authorizes/fences; replay returns current authorized state without advancing; 409 in-progress/rate-limit.
- `POST /deliveries/{delivery_id}/reconcile` body: `{idempotency_key, outcome:"delivered"|"not_delivered", part_index, uncertainty_id, provider_message_id?}` → authorizes run under source locks, validates exact unknown part/token, commits decision with ID-only scoped receipt; stale token/part 409 `stale_uncertainty`; conflicting same-key body 409 `key_conflict`.
- Existing decision route remains `POST /approvals/{approval_id}/decision` (corrected handoff text); `/simulate` remains for local simulation only and rejects Telegram-bound approval.

## 7. Telegram configuration variable names only

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_ALLOWED_CHAT_ID`
- `TELEGRAM_WEBHOOK_SECRET`
- `TELEGRAM_DELIVERY_ENABLED`
- `TELEGRAM_POLLING_ENABLED`

No values are committed or echoed. `compose.yaml` forwards them to API from environment/Compose `--env-file`; defaults disable live delivery and polling.

## 8. Approval and authorization behavior

- Source-run locks (`approvals.lock_item` / `Sources.authorize_run`) precede delivery create/attempt/reconcile and replay result; source denial leaves delivery status/parts/events unchanged and returns no part text.
- Extended payload hash binds provider/destination/connection generation/version/run/item/grant/recipient/text. Changing text/recipient supersedes; disable/revoke/re-enable/identity reset increments generation and expires pending/approved Telegram approvals.
- Migration 0014 strict check rejects every partial-null channel combination while accepting all-null simulation and complete Telegram bindings.
- Runtime `getMe` identity must match stored verified bot id/username during client preparation/claim/fence and polling; mismatch or invalid credentials fail closed (status disabled/unverified, destination cleared, approvals expired, queued deliveries cancelled, no send) and require verify then explicit enable with fresh approval.
- Incoming updates never bind/authorize a destination; webhook requires verified bot identity and one active mode. Unauthorized chats, unsupported updates and unknown commands are safe metadata only.
- Disabling/revoking preserves historical Inbox/delivery records. Exports cannot carry channel credentials/bindings and imports require a local enabled connection.

## 9. Idempotency, concurrency and recovery guarantees

- One logical delivery per `(workspace, approval, provider)` with unique constraint and locked approval.
- Attempt receipts scoped `delivery-attempt:{delivery_id}`; insert atomically with `sending` claim/decision. Replaying same key returns current authorized record without resuming or advancing any newer attempt; different key concurrent claims get 409 while live; terminal state returns record.
- Reconcile receipts scoped `delivery-reconcile:{delivery_id}`; insert atomically with validated decision. Old decision with fresh key stale token/part rejected 409 with zero mutation; replay same key returns current authorized record without clearing a newer uncertainty.
- Each unknown transition (send timeout/5xx/invalid provider response or interrupted recovery) creates a new opaque `uncertainty_id` on the exact part; old tab/token cannot reconcile new unknown. UI displays exact part text, index and token.
- Multi-part continuation reuses attempt token across delivered parts, preserves delivered receipt, and revalidates before next part; revocation/disable/approval changes stop remaining pending parts and cancel delivery while keeping delivered part receipts. A crash between parts recovers to `ready`; old key replay does not advance, a fresh explicit attempt key continues remaining parts.
- Stale worker lease recovery marks unknown when a part was in flight; final fence checks token/live lease/immediate authorization before transport dispatch; `_finish` only applies matching token/status, so stale workers cannot overwrite newer state or send after recovery.
- Attempt/reconcile command receipts store only delivery ID. No message text in receipts.
- Telegram `sendMessage` still has no exactly-once guarantee; ambiguous outcomes remain explicit reconciliation.

## 10. Known limitations and ambiguous delivery scenarios

- Historical live verification below was executed on initial commit `f6c990a` against the real owner bot before this correction pass; correction-pass rules forbid real bot access/messages, so the corrected code was exercised only with deterministic fake Telegram transports. The current code has not been re-tested against real Telegram API.
- No public HTTPS webhook/tunnel exists; real incoming updates were historically verified via live polling, while webhook behavior (including new mode/verified-identity rules) is verified locally in tests/running container earlier/current tests only.
- Real chat 429/4xx/5xx/timeout/crash/multi-part destructive scenarios intentionally use fake transports, not real chat traffic.
- Single workspace, one Telegram connection, plain text only; no media/replies/edit/delete/entity formatting. Retry is explicit, no background auto-retry loop; no unattended recurring real delivery.
- Existing personal Compose stack was not running in this environment; its volumes were untouched. Migration `0014` upgrade from a synthetic 0013 database is tested; the owner's personal stack applies migrations on next API start.
- Independent re-review, owner practice/acceptance, personal pilot and N17 remain pending. No push/deploy.

## 11. Exact verification commands and test counts

Run with live delivery and polling disabled for checks; fake Telegram only.

- `uv run --locked python -m ruff format --check nexus migrations tests integration scripts` — passed.
- `uv run --locked python -m ruff check nexus migrations tests integration scripts` — passed.
- `uv run --locked python -m mypy nexus tests scripts migrations integration` — passed, 93 files.
- `uv run --locked python -m pytest` — 167 Python unit tests passed.
- `uv run --locked python -m pytest integration` — 144 PostgreSQL integration tests passed (17 original N16 + 12 new review regression tests + existing 115 baseline).
- `npm --prefix web run build` — TypeScript + Vite passed (existing third-party warnings only).
- `npm --prefix web test` — 17 web unit tests passed.
- `uv run --locked python scripts/check_editor.py` — clean API image build and 15 Playwright/Edge cases passed (4 Telegram browser cases).
- `uv run --locked python scripts/check.py` — passed: Ruff, mypy on 93 files, 167 Python unit tests.
- `uv run --locked python scripts/check.py --compose` — passed: Ruff, mypy, 167 unit tests, 144 PostgreSQL integration tests, clean API and demo Docker image builds, both Compose config checks, matching local/Compose JSON at two dates, restart/sources/daily/schedule/knowledge/agent demos; disposable stacks removed. Live delivery and polling were disabled for these checks; no real Telegram messages.

## 12. Real Telegram verification evidence (historical, safely redacted)

From initial N16 commit `f6c990a`, before review corrections and with no real bot access in this correction pass:

- Token was stored only in ignored `.local/telegram.env`; `getMe` verified `@nexusgithub_bot` (`id 9071958699`); `getWebhookInfo` showed no webhook.
- Owner sent `/start` and explicitly allowed one synthetic test message to chat redacted `***4566`.
- Disposable Compose stack: `/start` consumed by live local polling (`update_id 508952796`), approved synthetic Daily Briefing delivered with Telegram `message_id=2`, attempts 1, HTTP 200, duplicate API submissions preserved one receipt/message, disable cancelled queued second delivery `connection_disabled`, history and Inbox remained.
- New correction-pass behavior was verified with fake Telegram transports only; no real message, polling or webhook request touched Telegram. Refer to `learning/N16/review.md` for red-then-green regression evidence and distinction from historical live evidence.

## 13. UI references

- `web/src/InboxApproval.tsx` — Telegram connection panel with rebind/revoked guidance, delivery channel bound to `telegram:<chat_id>`, live state shown in approval metadata, primary Send only when approved Telegram has no current delivery and history loaded successfully, history error/Retry/Reload, exact uncertain part text/index/token with per-part Mark delivered/Confirm not delivered, retry only when due, terminal actions removed.
- `web/tests/telegram.spec.ts` — mocked browser coverage for channel binding, history error, lost response terminal hiding, retryable retry, exact uncertain part and stale reconciliation.
- Existing approval/editor/templates Playwright coverage preserved.

## 14. Outstanding blockers and unverified assumptions

- Independent Codex re-review of correction commit pending (not invoked here).
- Corrected code not re-tested with real Telegram bot (explicitly forbidden in correction prompt); historical live evidence remains `f6c990a` only.
- Public HTTPS webhook from Telegram servers not tested; local webhook endpoint tested via ASGI/in-container earlier; one-mode and verification rules tested with fake HTTP.
- Personal stack migration to 0014 not run on live personal volume (no stack running); isolated upgrade from 0013 passes.
- Owner practice, personal pilot, N17 and earlier N10 front findings remain open.

## 15. Recommended areas for independent Codex review

1. Receipt atomicity and stale decision/replay behavior for attempt/reconcile, including multi-part continuation and crashes between parts.
2. Source-lock authorization ordering for create/attempt/reconcile/replay and denial immutability.
3. Dispatch boundary/fence and race windows around prepare/getMe, claim, fence, lease recovery, revoke/disable/approval changes and remaining parts.
4. Runtime bot identity mismatch fail-closed transitions, revoked rebind flow and no credential persistence/logging.
5. Migration 0014 constraint correctness/backfill/downgrade guards for 0013 upgrades and all partial-null combinations.
6. Bot-partitioned update dedup/poll cursor/mode enforcement, week inactivity reset, webhook isolation and two-bot overlap.
7. UI action validity, history error/reload, uncertainty display and Playwright mocks matching contract.

## 16. Reproducible manual acceptance procedure (personal vs disposable)

### Personal installation (preserve volumes/data)

- `compose.yaml` declares project name `nexus-personal`. Do not use `down -v`, `--rmi`, volume removal or database resets on this path. Back up first; stop writers when scheduling schema maintenance.
- Existing personal path: `docker compose -f compose.yaml -f compose.editor.yaml --profile api up --build --wait api` (add `--env-file .local/telegram.env` only if opting into real Telegram). On start API upgrades schema through `0014`; verify workflow/Inbox history remains. Stop with `docker compose -f compose.yaml -f compose.editor.yaml --profile api stop` (no `-v`).
- If choosing live Telegram, verify/rebind/enable from the editor as described below; fresh approvals are required after revoke or bot change.

### Disposable verification installation (isolated, unique project)

Run from repository root in PowerShell. Choose a fresh explicit project for every command, including port discovery and cleanup; never rely on default project name:

```powershell
$project = "nexus-n16-" + ([guid]::NewGuid().ToString("N").Substring(0,10))
$compose = @("docker","compose","-p",$project,"-f","compose.yaml","-f","compose.editor.yaml","-f","scripts/daily.compose.yaml","--profile","api")
try {
  docker compose -p $project -f compose.yaml -f compose.editor.yaml -f scripts/daily.compose.yaml --profile api up --build --wait api
  $address = (docker compose -p $project -f compose.yaml -f compose.editor.yaml -f scripts/daily.compose.yaml --profile api port api 3730).Trim()
  # Open http://$address/editor/ for manual UI checks; API is loopback only.
} finally {
  docker compose -p $project -f compose.yaml -f compose.editor.yaml -f scripts/daily.compose.yaml --profile api down -v --rmi local
}
```

Add `--env-file .local/telegram.env` only for owner-authorized live testing; never print credentials. For local non-public incoming tests use polling opt-in with no configured webhook (one active mode). Expected flow: verify bot → enable → approve synthetic Telegram proposal → send → one receipt/message; duplicate attempt/create reuses receipt; disable/revoke cancels queued delivery and preserves history; after revoke, verify transitions to verified disabled, enable requires fresh approval, and stale uncertainty decisions return 409 without changing state. Destructive/ambiguous scenarios must use fake transport tests, not repeated real chat messages.
