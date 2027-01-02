# N16 handoff — External integrations (Telegram)

## 1. Base commit and local commits

- Expected and verified base commit: `c6f2451b7a27cdcaf9a0552e2f6f42418d6fd17a` (`N15: add a bounded LangGraph Inbox agent with durable tool budgets and recovery`).
- Branch: `agent/codex-nexus`.
- Final local implementation commit: `2b0ae71950e9f4b4791f86f558b1a3e9921289b1`.
- This handoff file is committed directly after the implementation commit. Current branch HEAD is the follow-up handoff-documentation commit; it adds only this file and contains no product-code changes. Nothing was pushed, deployed or published.

## 2. Implementation summary

N16 adds opt-in live Telegram delivery for an already approved local Inbox item without changing the default local simulation path. A server-side Telegram connection is verified with `getMe`/`getWebhookInfo`, explicitly enabled against an owner-configured chat allowlist, and bound into N12 approvals through provider, destination and connection generation. Approved text is split deterministically into durable 4096 UTF-16-code-unit parts, sent one part at a time as plain text, and recorded with Telegram message receipts or classified safe failures. Ambiguous outcomes are persisted as `unknown` and require explicit reconciliation. Incoming updates are handled by a secret-protected webhook endpoint or opt-in local long polling sharing one durable deduplicating processor. The editor exposes connection status/actions, live vs simulated channel selection, delivery history, retry and reconciliation controls.

## 3. Architecture decisions and rationale

- Keep existing `simulated` N12 flow and `/simulate` endpoint intact. Live delivery has separate tables and endpoints; a Telegram-bound approval rejects simulation and a simulation approval rejects live delivery.
- Store no bot token or webhook secret anywhere in PostgreSQL, API responses, command receipts, browser state, events, errors or template exports. Only environment configuration names and redacted/non-secret status are exposed. `httpx` logger is reduced to WARNING to avoid URL-path token logging.
- Require explicit `TELEGRAM_ALLOWED_CHAT_ID` plus an owner `enable` action. Incoming `/start` only records a safe authorized/unauthorized update status and never binds a destination.
- Bind provider, destination and connection generation into the extended approval payload hash. Any content edit creates a new revision/supersedes; disable/revoke/re-enable/identity change increments generation, expires pending/approved Telegram approvals and cancels ready/retryable deliveries.
- Persist one logical delivery per `(workspace, approval, provider)` and numbered parts. Persist `sending` before network I/O and the result after; never hold a database transaction open across the external HTTP call.
- Classify failures conservatively: 429 retryable with `retry_after`; pre-send connect/timeout failures retryable; 4xx/401 permanent with safe mapped codes; post-transmission timeouts, invalid provider responses and 5xx unknown. Explicit retry/reconcile only; no unattended background send loop.
- Webhook and long polling share validation/processing, durable `update_id` dedup and poll cursor. Polling refuses to start while `getWebhookInfo` reports a webhook, so one bot cannot have two consumers.
- Use existing `httpx==0.29.0`, FastAPI, PostgreSQL, Pydantic, React and existing editor design tokens; no new dependency or framework.

## 4. Changed files grouped by responsibility

Backend integration and transport:
- `nexus/telegram.py` — environment config, HTTP transport/error classification, safe redaction, message splitting, update parsing/processing, connection verification/enable/disable/revoke, update history, local polling.
- `nexus/deliveries.py` — durable delivery/part/event models, create/attempt/recover/reconcile logic, revalidation, cancellation, delivery API models and lists.

Approval and API wiring:
- `nexus/approvals.py` — optional Telegram supplier/destination/generation on proposals and hashes; connection-aware expiry; live-channel separation.
- `nexus/api.py` — Telegram status/verify/enable/disable/revoke/updates/webhook endpoints, delivery endpoints, recovery loop and opt-in polling lifespan task.
- `nexus/database.py` — schema version `0013`.

Database:
- `migrations/versions/0013_telegram.py` — connection, delivery, part, event, Telegram update/polling tables; approval channel columns/check; downgrade guard.

Frontend:
- `web/src/contracts.ts` — approval provider/destination, Telegram status, delivery/part/event types.
- `web/src/api.ts` — Telegram connection, delivery create/attempt/reconcile API methods.
- `web/src/InboxApproval.tsx` — Telegram status/actions panel, channel selection with fixed authorized recipient, live send button, delivery history/receipts/error codes/reconcile/retry controls.
- `web/src/run-inspector.css` — styles for the new panel/history within existing design language.
- `web/tests/telegram.spec.ts` — mocked browser check of connection state and channel/destination binding.

Tests:
- `tests/test_telegram.py` — unit coverage of config, splitting/Unicode, safe HTTP error classification, timeouts/redaction, getMe/webhook/updates, strict update parsing.
- `integration/test_telegram.py` — PostgreSQL persistence, concurrency, auth/revocation, webhook/polling and live-flow behavior with fake Telegram transport.

Documentation/configuration:
- `README.md`, `README.ru.md`, `DECISIONS.md`, `compose.yaml` — setup, behavior, limits, env forwarding, decision record.
- `learning/N16/index.md`, `learning/N16/review.md`, `learning/N16/handoff.md`.

Ignored local-only artifacts created during verification (not in git): `.local/telegram.env` (credentials/chat settings), `.local/live_verify.py` (disposable live verification script), built `web/dist`, `web/node_modules` and test caches.

## 5. Database schema changes and migrations

Migration `0013_telegram.py` (down revision `0012`):

- `approvals`: nullable `provider`, `destination`, `connection_generation`; check requires all null or `provider='telegram'` with non-null destination/generation > 0. Existing N12 rows remain null and hash-compatible.
- `integration_connections` PK `(workspace_id, provider)`, unique `connection_id`, status `disabled|enabled|revoked`, generation, bot id/username, destination id/label, verified/webhook timestamps, lifecycle timestamps, last safe error code.
- `external_deliveries` PK `(workspace_id, delivery_id)`, unique `(workspace_id, approval_id, provider)`, provider, destination, generation, approval revision, payload/content hashes, status `ready|sending|delivered|retryable|permanent|unknown|cancelled`, safe error/http/retry fields, attempt lease/token, timestamps; links to runs/versions and local Inbox with cascade.
- `external_delivery_parts` PK `(workspace_id, delivery_id, part_index)` with text, part status, safe error/http, Telegram message id, attempts, sent timestamp.
- `external_delivery_events` append-safe status index with status, optional part index, error code, timestamp (no message text or secrets).
- `telegram_updates` PK `(workspace_id, update_id)` with kind, status `accepted|ignored|unauthorized|unsupported|rejected`, optional normalized command.
- `telegram_poll_state` workspace cursor `last_update_id`.

Downgrade refuses if any delivery, Telegram update, connection or Telegram-bound approval exists. API server applies migrations at startup. Existing personal volumes were not accessed; upgrade is automatic on next API start.

## 6. New API endpoints and contracts

All routes under `/api/v1` and local-origin guarded except webhook (secret guarded by design):

- `GET /integrations/telegram/status` → safe connection/provider state; never returns token/secret/webhook URL.
- `POST /integrations/telegram/verify` `{idempotency_key}` → verifies bot with `getMe` + `getWebhookInfo`; 409 not configured, 502 provider failure safe code.
- `POST /integrations/telegram/enable` `{idempotency_key}` → explicit owner enable against current allowlist and live switch.
- `POST /integrations/telegram/disable` `{idempotency_key}` / `POST /integrations/telegram/revoke` `{idempotency_key}` → stop work, expire approvals, cancel active ready/retryable deliveries.
- `GET /integrations/telegram/updates?limit=&offset=` → safe update metadata only.
- `POST /integrations/telegram/webhook` — Telegram secret header, 64 KiB limit, `{ok, duplicate}` on success; 400/401/413/503 errors without secrets.
- `GET /inbox/{run_id}/{node_id}/deliveries?limit=&offset=` → delivery history for an authorized Inbox item.
- `GET /deliveries/{delivery_id}` → delivery record with parts and events.
- `POST /approvals/{approval_id}/deliveries` `{idempotency_key}` → creates/returns the single durable logical delivery for an approved Telegram proposal (201).
- `POST /deliveries/{delivery_id}/attempt` `{idempotency_key}` → creates/sends next pending part, returns delivery record; 409 for concurrent attempt or early retry.
- `POST /deliveries/{delivery_id}/reconcile` `{idempotency_key, outcome: "delivered"|"not_delivered", provider_message_id?}` → resolves only `unknown` delivery.

Existing `POST /approvals/{id}/decide` and `/simulate` contracts remain; extending proposals with optional `provider:"telegram"` and `destination` is backward compatible.

## 7. Telegram configuration variable names only

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_ALLOWED_CHAT_ID`
- `TELEGRAM_WEBHOOK_SECRET`
- `TELEGRAM_DELIVERY_ENABLED`
- `TELEGRAM_POLLING_ENABLED`

`compose.yaml` forwards them to the API from the shell/Compose env file. Defaults disable live delivery and polling. No values are committed.

## 8. Approval and authorization behavior

- Telegram proposal requires an enabled connection row matching `destination`, canonical recipient `telegram:<chat_id>`, and extended hash over provider/destination/generation/version/run/item/grant/recipient/text.
- Creation and every part attempt lock and revalidate approval status/hash/expiry, source permission and workspace grant, allowlist/server switch/connection status/generation/destination.
- Changing text or recipient creates a new revision and supersedes prior; disable/revoke/re-enable/identity change increments generation and expires pending/approved Telegram approvals; queued/ready deliveries are cancelled.
- Incoming updates never authorize a destination. Unauthorized chats, unsupported updates and unknown commands are rejected/recorded safely without content.
- Disabling/revoking does not delete historical Inbox/delivery records. Template exports contain no channel bindings or credentials and cannot inherit another installation's send permission.

## 9. Idempotency and recovery guarantees

- Repeated create submissions with same/different keys return the same single delivery; unique constraint plus locked approval prevent duplicate logical requests.
- One attempt at a time via delivery row lock and lease; concurrent second attempt returns `delivery_in_progress`; repeated attempt after `delivered` returns stored receipt without sending.
- Committed `sending` before network call; result committed separately. Crash/stale lease recovery marks `unknown` if a part was in flight (no blind resend), or `ready` if interruption happened before a part started. `unknown` requires explicit owner reconciliation; `not_delivered` makes pending parts eligible only on next explicit attempt.
- Per-part delivered state/receipt; retry skips delivered parts. 429 blocks until `next_attempt_at` from `retry_after`; connection failures retryable; 4xx permanent; ambiguous timeouts/5xx unknown.
- Durable webhook/polling `update_id` dedup and cursor make repeated webhook requests/poll redelivery safe; polling refuses webhook coexistence.
- No claim of exactly-once external Telegram delivery.

## 10. Known limitations and ambiguous delivery scenarios

- No general exactly-once guarantee; Telegram `sendMessage` result can be lost after delivery. Unknown outcomes stay blocked until reconciliation.
- No background automatic retries for retryable deliveries (explicit attempt/UI retry only); no unattended recurring real delivery.
- Single workspace, one Telegram connection, plain text only; no media, replies, Markdown/entities, edit/delete, groups/channels administration or message-history lookup via bot API. Reconciliation depends on owner checking the chat.
- No public HTTPS endpoint/tunnel created or configured; real Telegram webhook delivery was not live-tested, only local endpoint behavior and live polling/outbound were live-tested.
- Existing personal Compose stack was not running and not migrated; disposable stack verified schema upgrade and the current clean API/demo image builds passed in `scripts/check.py --compose` and `scripts/check_editor.py` without local dependency overlays.
- Independent Codex review, owner practice/acceptance, personal pilot and N17 remain pending.

## 11. Exact verification commands and test counts

- `uv run --locked python -m ruff format --check nexus migrations tests integration scripts` — passed.
- `uv run --locked python -m ruff check nexus migrations tests integration scripts` — passed.
- `uv run --locked python -m mypy nexus tests scripts migrations integration` — passed, 91 source files.
- `uv run --locked python -m pytest` — 167 Python unit tests passed.
- `uv run --locked python -m pytest integration` — 132 PostgreSQL integration tests passed (17 N16, including migration upgrade/downgrade guard; baseline preserved).
- `npm --prefix web run build` — passed TypeScript + Vite production build (existing third-party directive/chunk-size warnings only).
- `npm --prefix web test` — 17 web unit tests passed.
- `uv run --locked python scripts/check_editor.py` — clean API image build passed; 12 Playwright/Edge browser cases passed (including new mocked Telegram UI case).
- `uv run --locked python scripts/check.py` — passed (Ruff, mypy, 167 tests).
- `uv run --locked python scripts/check.py --compose` — passed: Ruff, mypy, 167 unit tests, 132 integration tests, clean API and demo Docker image builds, both Compose config checks, matching local/Compose JSON at two dates, restart/sources/daily/schedule/knowledge/agent demos; disposable stacks removed.

## 12. Real Telegram verification evidence (safely redacted)

- Token provided by owner was stored only in ignored `.local/telegram.env`; never printed, committed, returned by API or stored in database. Token format verified via official Bot API.
- `getMe`: `ok=true`, `is_bot=true`, `id=9071958699`, `username=nexusgithub_bot`.
- `getWebhookInfo` before changes: `url_present=false`, `pending_update_count=0`; existing webhook not overwritten, no pending updates discarded.
- Owner sent `/start` and explicitly confirmed permission for one synthetic message to the owner-controlled test chat. Destination is redacted as `***4566`.
- Disposable Compose stack using real bot environment with local polling + live delivery:
  - Verify bot: `webhook_present=false`; status `disabled` before enable.
  - Local polling consumed real owner `/start`: `update_id=508952796`, recorded `accepted` command `/start`.
  - Enable: status `enabled`, bound destination matching allowlist.
  - Local webhook on running container: wrong secret → 401; duplicate already-seen update with valid secret → 200 `duplicate=true`.
  - Approved synthetic Daily Briefing delivery: delivery id `693da42a-a8cd-4072-ba50-efd0c789bfee`, status `delivered`, HTTP 200, one part, Telegram `message_id=2`, attempts `1`, destination `***4566`.
  - Repeated create with new key returned same delivery id; repeated attempt returned same delivered receipt and message id, attempts stayed `1` (no duplicate send).
  - Second approved queued delivery remained unapproved-send after disable: after `Disable Telegram` it became `cancelled` with `connection_disabled`; attempt stayed cancelled; no second real message. History contained both records; Inbox item still HTTP 200.
  - No token/secret appeared in delivery detail/status responses or database dump assertion in tests.
- Synthetic text used only; no private source data sent. Real 429/4xx/5xx/timeout/crash scenarios were not generated on real chat (covered by fake transport tests).

## 13. UI references

- `web/src/InboxApproval.tsx` — **Telegram connection** panel (status, bot, destination, server switch, polling/webhook indicators, Verify/Enable/Disable/Revoke), **Delivery channel** selector when enabled, locked `telegram:<chat_id>` recipient, **Send via Telegram**, delivery history with part receipts/error reasons and Retry/Reconcile buttons.
- `web/tests/telegram.spec.ts` — browser scenario with mocked enabled Telegram status checks panel and bound recipient/channel without sending any message.
- Existing approval Playwright scenario still passes with local simulation default and unchanged layout/viewport behavior. Screenshots are generated by existing `NEXUS_SHOTS` option on demo runs; no new committed screenshot files.

## 14. Outstanding blockers and unverified assumptions

- Independent Codex review has not been performed (per owner protocol; do not claim otherwise).
- Owner practice/lesson completion and personal pilot remain pending.
- Real public HTTPS webhook delivery from Telegram servers was not tested; local webhook endpoint was verified against the running container and automated tests, while real incoming was verified via live local polling.
- Real chat delivery was one message (and queued cancellation with no send); multi-part, 429/4xx/5xx/timeout/crash scenarios use deterministic fake transports.
- Existing personal stack migration was not applied because no Nexus personal stack was running in this environment; disposable upgrade path was tested. Check any local `.local` overlays if the owner's machine still uses old N15 mount overlays before starting Compose.
- N17 not started. No push/deploy/public tunnel/unattended recurring send.

## 15. Recommended areas for independent Codex review

1. Hash approval binding and revalidation lock order in `approvals.py` / `deliveries.py` (approval/connection/generation/destination/source/grant; concurrent revoke/disable/attempt).
2. Crash/unknown/reconciliation state transitions and lease handling in `deliveries.py` (ensure no path can automatically duplicate external effect).
3. Secret handling in `telegram.py` and API/webhook error paths (no token in URLs/logs/DB/responses; webhook secret comparison/size/validation).
4. Webhook/polling single-consumer invariant and sticky update cursor semantics.
5. Migration 0013 constraints/FKs/downgrade guard and compatibility of null channel columns for existing N12 history.
6. UI channel invalidation/reconcile/retry flow and preservation of local simulation when Telegram is absent/disabled.
7. Template/export isolation and multi-workspace connection authorization.

## 16. Reproducible manual acceptance procedure

1. Confirm ignored `.local/telegram.env` exists locally (values not shown/committed) with the five variable names, owner allowlist set, `TELEGRAM_DELIVERY_ENABLED=1`, optional `TELEGRAM_POLLING_ENABLED=1`. Ensure bot has no conflicting webhook or disable polling if using a webhook.
2. Start disposable/owned stack: `docker compose --env-file .local/telegram.env -f compose.yaml -f compose.editor.yaml -f scripts/daily.compose.yaml --profile api up --build --wait api`; open printed loopback address `/editor/`.
3. Create/publish Daily briefing, create sample Inbox run, open **Review Inbox item**.
4. In **Telegram connection**, **Verify bot** → check username and webhook state; **Enable live delivery**.
5. Create proposal → choose **Telegram** destination/channel → inspect exact text → **Submit for approval** → **Approve** → **Send via Telegram**. Observe one delivered record with Telegram message id and one chat message.
6. Re-click send / replay API command; verify no duplicate message and attempts unchanged. Create a second approved delivery without sending, click **Disable Telegram**; verify queued delivery becomes `cancelled/connection_disabled`, history and Inbox remain. Optionally re-enable, create fresh approval, and test reconciliation with a simulated unknown in tests.
7. Stop stack with `down -v --rmi local` after disposable verification; never use `down -v` on personal volumes.
