# N16 local verification

Baseline `c6f2451`. N16 adds opt-in live Telegram delivery for an approved local Inbox item. Default local simulation, workflow execution, templates, scheduling and the editor remain available without a bot token. The implementation was self-reviewed; independent Codex review has not run yet.

## Architecture and boundaries

- Provider configuration is read only by the server from `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_CHAT_ID`, `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_DELIVERY_ENABLED` and `TELEGRAM_POLLING_ENABLED`. The token and webhook secret are never sent to the browser, stored in PostgreSQL, written to command receipts, events, delivery history, errors or exported templates.
- The existing HTTP stack (`httpx==0.29.0`) is used; no new Python dependency was added. Bot API behavior was checked against the current official Telegram Bot API 10.5 documentation.
- An explicit destination allowlist plus an owner enable action defines the authorized chat. Incoming updates, including `/start`, never establish or modify a destination. `getMe` and `getWebhookInfo` verify the bot and report an existing webhook without overwriting it or clearing pending updates.
- N12 proposals gain optional provider, destination and connection generation. Telegram proposals require an enabled connection with that exact destination and the canonical `telegram:<chat_id>` recipient. The payload hash covers provider, destination, generation, version, run, item, grant, recipient and exact text. Editing content or changing destination/connection/generation supersedes or expires earlier approval.
- Delivery creation and each part attempt recheck approval state, hash, expiry, source permission, simulation/owner grant, allowlist, server switch, current connection status, generation and destination. Disable, revoke, identity change or re-enable increments generation and expires pending or approved Telegram approvals and cancels ready/retryable deliveries. Source revocation deletes the linked Inbox and cascading deliveries, and blocks attempts.
- One logical external delivery is unique per workspace, approval and provider. It stores numbered durable parts with independent status, Telegram message ID and attempt count. Text is plain by default and split deterministically by 4096 UTF-16 code units without breaking Unicode; completed parts are never resent.
- The delivery state machine persists `sending` before the network call and records the result in a separate transaction. HTTP 429 stores `retry_after` and blocks early retry; pre-send connection failures are retryable; 4xx errors are permanent; send timeouts after transmission, unreadable provider responses and 5xx are `unknown`. A stale lease recovers to `unknown` when a part was in flight, or `ready` when interruption happened before sending. Unknown outcomes require explicit reconciliation; no automatic resend or unattended recurring send loop exists.
- The webhook endpoint requires the Telegram secret header, enforces a 64 KiB body limit, validates update structure strictly, deduplicates `update_id` durably, handles unsupported updates and unauthorized chats or commands, and stores only safe metadata without message text. Opt-in local long polling uses the same processor, persists its cursor and refuses to run while a webhook exists.
- Migration 0013 adds connection, delivery, part, event, update and polling-state tables and approval channel columns. Downgrade is refused while Telegram history, connections or channel approvals exist. Disabling or revoking a connection preserves historical Inbox and delivery records.

## Results

- `uv run --locked python scripts/check.py`: Ruff formatting and lint passed; strict mypy passed on 91 files; 167 Python unit tests passed.
- `uv run --locked python -m pytest integration`: 132 PostgreSQL integration tests passed, including 17 N16 cases. Coverage includes missing config, invalid credentials, unauthorized destination, destination change, expiry, approval replay, revocation before dispatch and while queued, concurrent attempts, duplicate API submissions, duplicate updates, invalid webhook secrets, malformed and oversized webhook payloads, unsupported updates, 429 `retry_after`, permanent 4xx, 5xx ambiguity, connection failures, pre-send vs ambiguous timeouts, crash recovery, restart/replay receipts, oversized Unicode message parts, per-part resume, secret redaction, export safety, media/source revocation, migration downgrade guard and backward-compatible simulation.
- `npm --prefix web run build` passed TypeScript and Vite production build with the existing third-party directive and bundle-size warnings.
- `npm --prefix web test`: 17 web unit tests passed.
- `uv run --locked python scripts/check_editor.py`: the clean API image build passed and 12 Playwright/Edge browser cases passed, including a mocked Telegram connection/channel UI scenario without any real message.
- `uv run --locked python scripts/check.py --compose` passed: Ruff, mypy, 167 Python unit tests, 132 PostgreSQL integration tests, clean API and demo Docker image builds, both Compose config checks, matching local/Compose JSON at two demo dates, and the restart, sources, daily, schedule, knowledge and agent demos. Disposable stacks were removed after each check; no existing user database was dropped or reset.

## Controlled live verification with the owner bot

- Bot verified through official `getMe`: `@nexusgithub_bot` (`id 9071958699`). Initial and repeat `getWebhookInfo` showed no webhook configured.
- Owner sent `/start` to the bot and explicitly confirmed sending one synthetic test message to that test chat. The bot token and webhook secret were stored only in ignored `.local/telegram.env`; the chat ID is redacted here as `***4566` and full delivery/chat identifiers are not committed.
- Disposable Compose stack with real server environment variables and local polling enabled:
  - `Verify bot` succeeded and reported `webhook_present=false`.
  - Real local polling consumed the owner `/start` update (`update_id 508952796`) and recorded it as accepted, proving real `getUpdates` behavior.
  - `Enable live delivery` bound the explicit allowlisted destination.
  - The running container's webhook endpoint rejected a wrong secret with 401 and accepted the already-seen update as a duplicate with 200, without a second side effect.
  - A synthetic Daily Briefing Inbox item produced an approved Telegram proposal and one live delivery: status `delivered`, HTTP 200, one part, Telegram `message_id=2`, attempts `1`.
  - Repeating create with a new key returned the same delivery; repeating attempt returned the same delivered receipt and message ID with attempts still `1`.
  - A second approved delivery kept queued was cancelled by `Disable Telegram` (`connection_disabled`); an attempt afterward stayed cancelled and sent nothing. History still showed both deliveries and the Inbox item returned 200.
- Destructive/ambiguous scenarios were exercised only through the fake transport in integration/unit tests, not by spamming the real chat.

## Limits and unverified areas

- No public HTTPS endpoint or tunnel was created, so Telegram did not deliver a webhook to Nexus servers in live mode. The webhook path was verified locally in the running container and by the automated suite; real incoming updates were verified with live local polling.
- Live Telegram tests did not intentionally trigger 429, 4xx, 5xx, read timeouts, crashes or oversized multi-part chats. Those cases are covered with deterministic fake transport tests.
- Telegram `sendMessage` provides no general exactly-once guarantee. An unknown outcome stays blocked until owner reconciliation.
- Current scope is one workspace, one Telegram connection, plain text messages without media/replies/formatting entities, and explicit retry rather than background automatic retries.
- Existing personal Compose stack/volumes were not running in this environment and were not touched. A fresh disposable installation migrated from base to schema 0013 and ran the live flow; applying migration 0013 to the owner's existing stack happens when its API next starts.
- Owner practice, independent Codex review, and N17 remain open. No push, deployment, public tunnel or unattended recurring real delivery was performed.
