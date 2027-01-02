# N16 handoff — External integrations (Telegram) — third review correction

## 1. Base commit and local commits

- Original module base: `c6f2451b7a27cdcaf9a0552e2f6f42418d6fd17a` (N15).
- First reviewed implementation: `f6c990a28d0a44ba0d776c2130b03e18ae282ce9` (failed first review).
- First correction: `6d8646798311ce8c0b6cabf59dc8d4b3fdc0b158` plus handoff `d95177c2d0a963272a14a6b0b3b27796533dfe66` (failed second review with three findings).
- Second correction implementation: `74370ef6746256968a0ba7177170091bc6052b65` plus handoff `faa6033c6089ce78480b1c1a85133e4a8c267732` (failed third review with one P1 finding: live worker lost DB advisory session then resumed after lease expiry/replacement).
- Third correction implementation commit: `aa0343b6bd64333f10ad2d15f3e08399546402bb` (range `faa6033c6089ce78480b1c1a85133e4a8c267732..aa0343b6bd64333f10ad2d15f3e08399546402bb`).
- This handoff is committed immediately after the third correction implementation commit; branch `agent/codex-nexus` HEAD is the handoff commit. No push, deploy or external review was performed. All three independent review files remain untouched.

## 2. Implementation summary

N16 adds opt-in live Telegram delivery for an approved local Inbox item while preserving local simulation by default. Server-side environment credentials verify bot identity; explicit owner allowlist plus enable binds destination; approval payload hash binds provider/destination/connection generation. Approved plain text is split into durable parts (4096 UTF-16 units), sent one part at a time with receipts or safe failure classes, and ambiguous outcomes require reconciliation bound to an opaque per-part uncertainty token and part index. Webhook or opt-in polling share validation with per-bot dedup/cursors and one active input mode. UI exposes real state, history errors, exact uncertain part reconciliation and only valid actions.

Third correction pass fixes the remaining dispatch ownership issue after `faa6033`:

- **Dispatch exclusivity survives loss of the database session while the worker process is alive.** `nexus/locks.py` now combines a PostgreSQL session/transaction advisory lock with a single-host OS file lock held by the live process (`NEXUS_DISPATCH_LOCK_DIR`, default `<temp>/nexus-dispatch-locks`; Compose API mounts `/tmp` tmpfs under read-only root). If the PostgreSQL lock connection is invalidated/lost while the worker still lives, the OS file lock remains held, so recovery/reconcile/new attempt/revoke observe in-flight (`recover_stale` returns 0 or API returns `409 delivery_in_progress`) and cannot dispatch a replacement. Actual worker process death releases the OS lock (and DB session lock), allowing normal lease-expiry recovery/reconciliation/new dispatch.
- No new unlocked authorization query; no DB transaction is held across HTTP. Competing operations use nonblocking OS+DB try-locks and report explicit conflict or skip recovery.
- Deployment limit: supported single-host setup where dispatch and recovery share the same lock directory/filesystem namespace; multi-host locking requires a shared filesystem lock quality not provided or verified here. Docker Compose mount of `/tmp` is in the API container; cross-container dispatch is not supported without a shared lock directory.
- All prior fixes preserved: source-locked authorization/replays, ID-only scoped receipts, per-part uncertainty decisions, runtime bot identity fail-closed, active receipt preservation on competing invalid credentials, migration legacy archive partitioning, UI state/actions.

## 3. Architecture decisions and rationale

- Keep existing local simulation and `/simulate`; Telegram live delivery is separate durable model/endpoints. Approval hash covers provider, destination, generation, version, run, item, grant, recipient and exact text; migration 0014 tightened CHECK to explicit non-null live provider.
- Credentials/webhook secret never enter DB, responses, receipts, events, templates or logs. Runtime `getMe` identity must match stored verified bot id/username before dispatch and polling; mismatch/invalid credentials fail closed and require verify then explicit enable.
- Dispatch ownership: `nexus/locks.py` workspace lock key `nexus:telegram-dispatch:<workspace>`. Live attempt sequence: replay check -> prepare client/getMe -> acquire nonblocking OS file lock + PostgreSQL session advisory lock (else `409 delivery_in_progress`) -> `_claim` short tx writes scoped attempt receipt + `sending` -> `_fence` short tx rechecks token/lease/identity/connection/approval/grants -> transport call -> `_finish` short tx -> continuation under same locks. Locks are released only after the whole attempt returns or process dies. The OS file lock is process-lifetime and independent of PostgreSQL; the advisory lock coordinates DB transactions; DB transaction-lifetime try operations also acquire the OS lock transiently and release it after acquiring the advisory xact lock (the xact lock remains until commit, so a new live worker cannot race in; a live worker that lost its DB lock still blocks via OS lock). `locks.try_lock` also treats unexpired `sending` lease rows as in-flight.
- Revoke/disable/enable/verify, Telegram approval creation/transition/supersession, source revocation, inbox deletion, reconcile and recovery use nonblocking try-lock and fail `409 delivery_in_progress` (or recovery returns 0) when another live dispatch holds the OS lock or DB lock. No blocking waits and no open DB transaction across HTTP.
- Durable delivery row remains source of truth: `sending`, `attempt_token`, `lease_until`, per-part statuses and uncertainty tokens. Live worker losing DB session cannot be mistaken for dead process: OS file lock persists until process termination. Genuine process death releases OS lock, lease expires, recovery acquires lock and marks in-flight part unknown (or pre-send ready); reconcile and new explicit attempt proceed.
- Idempotency receipts: delivery-scoped (`delivery-attempt:{id}`, `delivery-reconcile:{id}`), ID-only; replays authorize sources and return current state without advancing newer attempts. Reconcile requires part_index + opaque uncertainty_id; stale/conflicting decisions 409.
- Failure classes: 429 retryable with retry_after; pre-send connect failures retryable; 4xx permanent; post-transmission timeouts/5xx/invalid response unknown; unknown requires reconciliation; no automatic resend/unattended recurring real delivery.
- Incoming: dedup/poll cursors partitioned by verified bot identity; webhook requires verified bot id and rejects while polling active; webhook never advances poll cursor; polling requires matching active `getMe` identity and refuses configured webhook; cursor resets after ≥7 days no update. Legacy unverifiable 0013/0014 updates/cursor archived separately and available via update history API `source="legacy"`.

## 4. Changed files grouped by responsibility

Backend:
- `nexus/locks.py` (new in second pass; extended here) — workspace OS file lock + PostgreSQL advisory try-locks + durable in-flight check; conflict `409 delivery_in_progress`; safe release after lost DB session/process death semantics.
- `nexus/deliveries.py` — session dispatch lock around claim/fence/send/finish/continuation; prepare-before-lock identity; invalid-credentials fail-closed preserving active send; reconcile/recovery lock; connection last-error updates only while enabled.
- `nexus/telegram.py` — require dispatch lock in verify/enable/disable/revoke; fail-closed connection preserving sending; legacy+live update history.
- `nexus/approvals.py` — dispatch try-lock for Telegram approval creation/supersession/decisions.
- `nexus/sources.py`, `nexus/inbox.py` — dispatch try-lock before source revocation/inbox deletion.
- `nexus/database.py` — schema `0015`.
- `compose.yaml` — API tmpfs `/tmp` for OS dispatch lock directory under read_only root; Telegram env forwarding.

Migrations:
- `0014_integration_fixes.py` — strict approval channel check; legacy archive tables with unverifiable 0013 updates/cursor; bot-partitioned live tables; uncertainty tokens.
- `0015_legacy_update_reset.py` — archives/clears existing live 0014 update/cursor state in already-upgraded DBs; downgrade no-op preserving history.

Frontend (from earlier passes, unchanged here):
- `web/src/contracts.ts`, `web/src/api.ts`, `web/src/InboxApproval.tsx`, `web/src/run-inspector.css` — Telegram connection/rebind guidance, real state, history errors/reload, exact uncertain part reconciliation, valid actions only.

Tests:
- `integration/test_telegram_review.py` — 21 regression tests (19 from prior passes + 2 new third-review deterministic tests):
  - `test_lost_database_session_with_live_worker_preserves_dispatch`: barrier pauses after real fence returns send; captures worker's PostgreSQL advisory lock connection via SQLAlchemy event and invalidates it while worker lives (OS file lock remains); expires lease 61s in DB; recovery returns 0; reconcile/new attempt/revoke return `delivery_in_progress`; release worker sends once and persists receipt message 5001; post-delivery attempt does not duplicate.
  - `test_actual_process_death_releases_interprocess_dispatch_lock`: child process holds `locks.session_lock`; parent expired sending delivery, recovery returns 0 while child alive; kills child process; OS lock releases, recovery returns 1 → unknown uncertainty → reconcile not_delivered → fresh attempt sends once.
  - Prior 19 tests preserved: post-fence revoke/disable/supersession/new attempt conflicts, expired lease recovery skip, worker loss recovery, invalid-credentials during active send (delivered+unknown), 0013/0014 migration legacy cursor archive, scoped receipts/uncertainty/source auth.
- `integration/test_telegram.py` — 17 N16 integration tests preserved.
- `tests/test_telegram.py` — 16 unit tests preserved.
- `web/tests/telegram.spec.ts` — 4 mocked browser scenarios preserved.

Docs/config:
- `README.md`, `README.ru.md`, `DECISIONS.md`, `learning/N16/index.md`, `learning/N16/review.md`, `learning/N16/handoff.md`; `compose.yaml` tmpfs `/tmp`.

Ignored local artifacts remain outside git: `.local/telegram.env`, `.local/live_verify.py`, `web/dist`, `web/node_modules`, caches. No credential values in tracked files.

## 5. Database schema changes and migrations

- `0013`: initial Telegram tables + approval channel columns.
- `0014`: strict all-or-null approval channel check (non-null provider required in live branch); creates legacy archive tables; archives unverifiable 0013 updates/cursor with `legacy_bot_id NULL`; clears live tables; adds NOT NULL `bot_id` partitions and `uncertainty_id` backfill/check.
- `0015`: forward cleanup for already-upgraded 0014 DBs: archives/clears live update/cursor rows with recorded bot id; no-op on fresh path after 0014 archive; downgrade no-op, 0014 downgrade guards legacy/uncertain/live state.
- Isolated temp-DB tests cover 0013→head high shared cursor + verified bot switch, and 0014→head already-upgraded cleanup; `SCHEMA = "0015"`. No personal volumes touched.

## 6. New/changed API endpoints and contracts

- `GET /integrations/telegram/status` — safe status incl. `input_mode`, no credentials.
- `POST /integrations/telegram/verify|enable|disable|revoke` — dispatch try-lock; `409 delivery_in_progress` while a live dispatch owns workspace lock; verify-after-revoke verified-disabled requiring explicit enable + fresh approval.
- `GET /integrations/telegram/updates` — live + legacy archive rows with `source`.
- `POST /integrations/telegram/webhook` — secret, 64 KiB, verified bot id required, `409` while polling mode active, per-bot dedup, no poll cursor move.
- `GET /inbox/{run}/{node}/deliveries`, `GET /deliveries/{id}` — authorized history incl. `uncertainty_id`.
- `POST /approvals/{approval_id}/deliveries` — single logical delivery; receipt ID only.
- `POST /deliveries/{delivery_id}/attempt` — OS+DB session dispatch lock; conflict `409 delivery_in_progress`; replay key returns current authorized state; invalid-credentials second request blocks future work while preserving active sending row/receipt.
- `POST /deliveries/{delivery_id}/reconcile` `{idempotency_key,outcome,part_index,uncertainty_id,provider_message_id?}` — source locks, dispatch try-lock `409`, exact part/token validation/stale conflict, ID-only receipt.
- Existing `POST /approvals/{approval_id}/decision`; `/simulate` local-only.

## 7. Telegram configuration variable names only

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_ALLOWED_CHAT_ID`
- `TELEGRAM_WEBHOOK_SECRET`
- `TELEGRAM_DELIVERY_ENABLED`
- `TELEGRAM_POLLING_ENABLED`

Optional deployment lock dir override name only: `NEXUS_DISPATCH_LOCK_DIR` (default `<temp>/nexus-dispatch-locks`). No values committed/echoed.

## 8. Approval and authorization behavior

- Source-run locks precede delivery create/attempt/reconcile and replay result; denial leaves delivery state unchanged and returns no part text.
- Extended approval hash binds provider/destination/generation/version/run/item/grant/recipient/text; changing content/recipient/connection invalidates prior authorization; strict migration CHECK rejects partial-NULL channel rows.
- Runtime `getMe` identity must match verified bot id/username; mismatch/invalid credentials fail closed for future work while preserving active ownership/receipts; verify + explicit enable + fresh approval required afterward.
- Incoming updates never bind destination; webhook requires verified identity/mode; legacy unverified history archival only and does not suppress current verified polling.
- Revoke/disable preserve historical Inbox/delivery records; exports carry no credentials/bindings and imports need local connection.

## 9. Idempotency, concurrency and recovery guarantees

- One logical delivery per approval/provider (unique + locked approval); delivery-scoped receipts ID-only atomic with claim/decision.
- Dispatch serialized per workspace on supported single-host setup by process-lifetime OS file lock plus PostgreSQL advisory lock held from before final authorization through transport call and outcome commit; competing operations get `409 delivery_in_progress` or recovery skips. No DB transaction across HTTP.
- Live worker losing its PostgreSQL lock session while process remains alive keeps the OS file lock; recovery/reconcile/new dispatch/revoke cannot proceed until worker releases/exits. Actual process death releases OS lock and DB session lock, allowing lease-expiry recovery. This is not an unconditional stale-worker guarantee for arbitrary hosts sharing no filesystem: multi-host lock coordination is unsupported/unverified.
- Reconcile bound to exact part_index + opaque uncertainty_id; stale/wrong token/part/fresh-key 409 with zero mutation; same-key replay returns current authorized state without clearing newer unknown or resending; conflict key 409.
- Multi-part continuation preserves delivered receipts, stops remaining on invalidated/closed connection or approval invalidation; crash between parts recovers to ready while earlier receipt preserved; explicit fresh key continues.
- Invalid-credentials competing request preserves active sending row/token; successful provider result persists receipt; unknown remains ambiguous/reconcilable; pending parts blocked, no duplicate.
- Telegram `sendMessage` has no exactly-once guarantee; ambiguous outcomes explicitly reconciled; no automatic resend.

## 10. Known limitations and ambiguous delivery scenarios

- Supported dispatch exclusion is single-host with one shared lock directory/filesystem namespace (Compose API uses container `/tmp` tmpfs; multiple API containers/hosts need shared storage or another lock service, not implemented/verified). Multi-process on same host sharing temp dir works.
- OS file lock path must be writable; read-only containers require tmpfs/shared mount. Lock files remain in lock dir (not deleted) to avoid inode races.
- No real Telegram access/messages in any correction pass; all behavior verified with fake transport and disposable PostgreSQL. Historical live evidence only f6c990a.
- Competing operations choose immediate `409 delivery_in_progress`/skip rather than blocking; caller retries after in-flight resolution. Workspace-scoped lock serializes one live Telegram dispatch and briefly conflicts with source/inbox/approval operations in same workspace.
- Public HTTPS webhook/tunnel not live-tested; single workspace, plain text, explicit retry only; no background retry loop/unattended recurring real send.
- Legacy archives unverifiable by provenance; live dedup/cursor reset may re-observe pending updates as metadata once with no external side effect.
- Personal stack not running/migrated; migrations apply next API start. Independent re-review, owner practice, personal pilot, N17 pending. No push/deploy.

## 11. Exact verification commands and test counts

Run with live delivery and polling disabled; fake Telegram only.

- `uv run --locked python -m ruff format --check nexus migrations tests integration scripts` — passed.
- `uv run --locked python -m ruff check nexus migrations tests integration scripts` — passed.
- `uv run --locked python -m mypy nexus tests scripts migrations integration` — passed, 95 files.
- `uv run --locked python -m pytest` — 167 Python unit tests passed.
- `uv run --locked python -m pytest integration` — 153 PostgreSQL integration tests passed (17 N16 integration + 21 review regression + 115 existing baseline).
- `npm --prefix web run build` — passed (existing third-party warnings only).
- `npm --prefix web test` — 17 web unit tests passed.
- `uv run --locked python scripts/check_editor.py` — clean API image build and 15 Playwright/Edge cases passed.
- `uv run --locked python scripts/check.py` — passed: Ruff, mypy on 95 files, 167 Python unit tests.
- `uv run --locked python scripts/check.py --compose` — passed: Ruff, mypy on 95 files, 167 unit, 153 PostgreSQL integration, clean API and demo Docker image builds, both Compose config checks, matching local/Compose JSON at two dates, restart/sources/daily/schedule/knowledge/agent demos; disposable stacks removed; live delivery/polling disabled, fake tests only.

Interleavings covered deterministically: post-fence revoke/disable/supersession/new attempt conflict; expired lease recovery skip + reconcile/new key conflict then one send; live worker lost DB session with OS lock retained blocks recovery/reconcile/new attempt/revoke and one send persists receipt 5001 after release; actual child process death releases OS lock, recovery→unknown→reconcile→one send; invalid credentials during active send preserves delivered receipt/unknown token, blocks pending/no duplicate; 0013 high cursor ignored for verified bot with lower/overlap IDs once; 0014 already-upgraded live rows/cursor archived/cleared.

## 12. Real Telegram verification evidence (historical, safely redacted)

From initial `f6c990a` only; corrections used fake transport only:

- `@nexusgithub_bot` verified via `getMe` (`id 9071958699`), no webhook.
- Owner sent `/start` and confirmed one synthetic message to chat redacted `***4566`.
- Disposable Compose: real polling consumed `/start` (`update_id 508952796`); synthetic Daily Briefing delivered `message_id=2`, attempts 1, HTTP 200; duplicate submissions one receipt; disable cancelled queued second delivery `connection_disabled`; history/Inbox remained.

## 13. UI references

- `web/src/InboxApproval.tsx` and `web/tests/telegram.spec.ts`: Telegram connection/rebind guidance, channel binding, real delivery state, history error/Retry/Reload, hidden primary Send when delivery exists/history not loaded, exact uncertain part text/index/token with Mark delivered/Confirm not delivered, retry only when due, terminal actions removed; 4 mocked browser cases (part of 15 Playwright/Edge).

## 14. Outstanding blockers and unverified assumptions

- Independent Codex re-review of this third correction commit pending.
- Corrected code not re-tested with real Telegram bot or public HTTPS webhook; historical live evidence only f6c990a.
- Multi-host/inter-container OS lock coordination unsupported/unverified; single-host shared lock dir tested.
- Personal stack migration 0013/0014 → 0015 not run on personal volume; isolated upgrade tests passed.
- Owner practice, personal pilot, N17, earlier N10 findings remain open.

## 15. Recommended areas for independent Codex review

1. OS file lock lifecycle on Windows/Linux (msvcrt/fcntl), invalidation/process death semantics, lock-dir configuration/writability, Docker tmpfs, same-process different-thread behavior.
2. Ordering between file lock, DB advisory session/xact locks, transactional try-lock release, recovery skip and API conflicts; no deadlocks/unlocked checks.
3. Active send preservation on identity failure; scoped receipts/uncertainty reconciliation after dispatch-lock changes.
4. Migration 0014/0015 legacy archive behavior, upgrade from fresh 0013 and already-upgraded 0014, downgrade guards.
5. Documentation accuracy for single-host limitation and removed unconditional stale-worker guarantee.

## 16. Reproducible manual acceptance procedure (personal vs disposable)

### Personal installation (preserve volumes/data)

- `compose.yaml` project name `nexus-personal`. Never use `down -v`, `--rmi`, volume removal or DB resets; back up first; stop writers for schema maintenance.
- `docker compose -f compose.yaml -f compose.editor.yaml --profile api up --build --wait api` (add `--env-file .local/telegram.env` only for opted live Telegram). API mounts `/tmp` tmpfs for lock files and upgrades through schema `0015`; verify workflows/Inbox history remain. Stop with `docker compose ... stop` (no `-v`).
- Live Telegram: verify → enable → fresh approval → send; competing operations while live dispatch active return 409; revoked/bot change requires verify again, explicit enable and fresh approval.

### Disposable verification installation (unique explicit project)

```powershell
$project = "nexus-n16-" + ([guid]::NewGuid().ToString("N").Substring(0,10))
try {
  docker compose -p $project -f compose.yaml -f compose.editor.yaml -f scripts/daily.compose.yaml --profile api up --build --wait api
  $address = (docker compose -p $project -f compose.yaml -f compose.editor.yaml -f scripts/daily.compose.yaml --profile api port api 3730).Trim()
  # Manual UI at http://$address/editor/ (loopback only)
} finally {
  docker compose -p $project -f compose.yaml -f compose.editor.yaml -f scripts/daily.compose.yaml --profile api down -v --rmi local
}
```

Every disposable command includes `-p $project` for port lookup and cleanup. Add `--env-file .local/telegram.env` only for owner-authorized live testing; never print credentials. Expected: one receipt per approved message; competing operations in-flight get 409 and never duplicate; lost DB session while worker alive still blocks replacement; process death releases lock for recovery/reconciliation; stale uncertainty decisions 409; disable/revoke cancels queued work and preserves history; fresh approval needed after revoke/bot change. Keep destructive/ambiguous tests on fake transport.
