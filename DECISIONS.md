# Nexus · local engineering log

## 2026-12-29 · kickoff

Egor activated the personal project. Empty directory, no previous checkout, remote or release. The original owner document and the vault copy match byte for byte. The baseline is SPEC.md at b26cf25. Its historical deferred status predates activation. Keep progress here and preserve the original.

### N01 · verified · learning pending

Code `0f87913` · [review and evidence](learning/N01/review.md) · [learning handout](learning/N01/index.md). The initial CLI needed stricter timestamp validation and exact elapsed time. The independent recheck closed both findings.

> Создать Compose, независимый домен, тестовые часы, образцы недели, fake-модель и CLI тестового прогона.
>
> Одинаковые входы и время дают одинаковый результат. Демо без ключа.

1. Inject a frozen clock and a recorded model into a pure preview function. Use only a bundled synthetic week. No system time, private files, services or keys.
2. Expose a manual CLI with readable output and stable JSON. Compare two runs, change the input day, exercise the reference Tuesday and reject invalid dates.
3. Run Windows and isolated Compose, check formatting, types and tests. Attach an independent review and a separate practice handout.

N01 is a preview in memory. No publication, scheduling, persisted Inbox, real model, external delivery or pilot. No Extract infrastructure. Later modules remain planned as in SPEC.md.

### Independent design review · spec-only · b26cf25

Proceed with N01. Two low findings require an input-sensitive oracle and explicit offline setup boundaries. Use a single read-only container with no network, ports or mounts. Compare the actual item IDs, revisions and times. A missing recording is an explicit error. The fixture date is interpreted in UTC.

Six medium ambiguities for later implementation, with working decisions below. Revisit at the dependent module. They are not verified features.

| SPEC.md | Decision |
|---|---|
| 78 | Freeze handlers, contracts, input and model revisions at run creation. Rollback changes the published pointer. Schedules remain pinned until explicitly changed. |
| 117 | Scope idempotency to workspace, operation, principal and key. Compare canonical payloads, reject differences with 409. Fence completion and outbox writes by current attempt and lease. |
| 118 | Version-independent occurrence identity. Claim the pinned version atomically, skip occurrences during pause, catch up only the latest eligible miss within two hours. Test DST folds and gaps explicitly. |
| 119 | Repair consumes an attempt. All model calls count against a single reserved run budget. Reconcile uncertain effects without automatic resends. |
| 104 | Reauthorize at source use, artifact access, replay and dispatch. Bind approval to the current grant and exact recipient and payload. |
| 149 | Before pilot, agree with Egor on seven scheduled slots, usefulness criteria and a second simple workflow without engine edits. Count missed slots. Keep dispatch simulated. Separate actual pilot evidence from the synthetic week. |

## N02 · verified · learning pending

Code `8c68b60` · [review and evidence](learning/N02/review.md) · [learning handout](learning/N02/index.md). Independent confirmation closed F1 on API error descriptions. N03 is next.

> Сделать реестр, Pydantic-схемы входов, выходов, портов и конфигурации, FastAPI-описание ошибок.
>
> Контрольный JSON проходит проверку. Неизвестный порт, несовместимый тип и второй корень отклонены.

1. Define v1 contracts for the compact template and a two-source demo. Keep N01 runnable with the standard library. Restrict source references to bundled demo identifiers.
2. Provide stateless validation at POST /api/v1/workflows/validate and catalog discovery at GET /api/v1/node-types. The ID-specific draft route depends on N03 storage. No execution, publishing, persistence, real connectors or external effects in N02.
3. Check the original JSON, invalid graphs, response shapes and both local and Compose entry points. Run independent review and prepare the exercise.

The v1 catalog covers ten types. Schedule configuration belongs to the future schedule resource. Only demo-notes and demo-calendar are accepted as source references. Scopes and retry estimates describe contracts only. An accepted graph has exactly one trigger and at most two mutually independent nodes at any point in its dependency order. A valid order does not authorize or perform any operation.

After two modules the two synthetic checks establish local setup and validation speed only. They do not measure database recovery, visual editing, source permissions or the seven-slot pilot. Keep the original estimate provisional until a durable execution path is timed.

## N03 · verified · learning pending

Code `9504e80` · [review and evidence](learning/N03/review.md) · [learning handout](learning/N03/index.md). Independent confirmation closed F1–F4. N04 graph execution is next.

> Проектировать миграции, черновик, immutable publish, сравнение версий, снимки входов и отказ устаревшей правке.
>
> Редактирование v2 не меняет запущенную v1. Позиция карточки не меняет digest исполняемой части.

1. Use PostgreSQL, Alembic and SQLAlchemy. Keep one local synthetic workspace selected by server configuration. No client-supplied workspace or real inputs. No database port on the host for the persistent installation.
2. Save typed drafts with optimistic revision checks. Revalidate under a workflow row lock at publication. Freeze used contracts, graph and layout. Compare versions and exercise concurrent writers with independent connections.
3. Persist dry-run requests and immutable demo inputs. Prove a queued run still reads v1 after v2. Execution belongs to N04, queue delivery to N05. Test upgrades and restarts, then request independent review.

### Storage boundaries

- The single local demo owner owns workflows, commands, versions, runs and run_inputs. The server selects the workspace. All state in these tables is synthetic and retained for the life of this demo volume. Resetting that volume removes all five tables and the command history. No real data, automatic backups, or personal storage share this volume. Add retention and source erasure before accepting private data.
- The Compose API uses a private Unix socket, with the PostgreSQL network disabled. Local trust and the bootstrap database role are limited to this demonstration. A future personal installation needs separate migration and application privileges and an authenticated owner before importing private data.
- A draft can have incomplete wiring. Closed node configurations are enforced when saving. Publication revalidates the full graph under the workflow lock. The latest number identifies the current publication. Node and edge array order and layout are excluded from the execution digest. Frozen metadata includes used port schemas, versioned node contracts and the recorded model revision. Future handlers must retain the semantics of each released type/version.
- API command keys are scoped to this owner workspace, operation and target. The successful response is committed atomically with the mutation. Identical retries return the original receipt, including its initial status. Read the current run separately. Immutable inputs and mutable run status have distinct rows.

## N04 · verified · learning pending

Code `13a6549` · [review and evidence](learning/N04/review.md) · [learning handout](learning/N04/index.md). F1–F3 independently confirmed fixed. N05 is next.

> Реализовать топологический порядок, branch, skip, join, детерминированный merge, отмену и журнал.
>
> Проверить ромб, цикл, один выключенный порт, ошибку обязательной ветки и разрешённый partial.

Use the immutable N03 run as input. Execute manually in a stable topological order with a transaction per local step. A separate step command makes cancellation boundaries reproducible. Keep merge@1 strict. Only merge@2 may explicitly accept an unavailable demo calendar. Join combines the selected task paths. N05 owns background delivery, leases and retries. No real Inbox or external effects in dry runs.

The demo operator starts execution explicitly. Commands lock the scoped run and commit each step together with its event. Subsequent requests read prior outcomes. An inactive port is distinct from an empty list. A strict merge with one missing mandatory branch blocks. An active-path join processes left then right and removes exact duplicates. The simulation always uses 09:00 UTC on the selected day. The JSON event cursor is for manual inspection. SSE belongs to N11.

The demo owner owns step_runs and run_events. Both are scoped to one workspace and retained with its disposable synthetic volume. Removing the volume removes both. The N04 downgrade is offline only. Stop all writers before the compatibility check. Adopt private-data retention, access and deletion rules before connecting real sources.

## N05 · verified · learning pending

Code `ffe0f14` · [review and evidence](learning/N05/review.md) · [learning handout](learning/N05/index.md). The N01–N05 local engine prototype now has durable background delivery. N06 is next.

> Реализация. Celery, Redis, lease, heartbeat, транзакционный outbox, сохранение результата шага и продолжение.
>
> Приёмка. Перезапуск между переходами не создаёт дубликат Inbox. Повторный запуск с тем же ключом возвращает прежний run.

Keep manual mode as the default. Opt into background delivery per run. PostgreSQL owns progress, the outbox and the lease on each attempt. Redis delivers opaque IDs to Celery. Use a separate synthetic Inbox for the restart experiment. Exercise rollback, competing claims, expiration and restart, then compare the original command receipt.

Enable the queue via compose.queue.yaml. Without that configuration, reject new background runs with 503 while serving saved receipts. One dispatcher fills an empty Redis queue and one Celery child processes a step at a time. This bounds queued copies when the worker is down. Parallel dispatchers would need coordinated capacity checks. Redis is ephemeral. A broker acknowledgement can be lost and delivery can repeat.

The database clock governs four-second leases, extended each second up to the deadline. The worker also enforces a ten-second local or sixty-second model task limit. A missing worker can lose its claim even on a pure step. Reclaim unfinished work at most twice. For transient handler failures, use the published retry policy, zero for pure steps and two for other steps. Recorded source failures follow graph policy. Every model step uses local fixtures. There are zero billable requests.

The synthetic owner retains outbox rows, attempts and demo_inbox in the same disposable PostgreSQL volume as the run. The Inbox row is unique per workspace, run and node. It commits with the step and event. This guarantee does not cover external effects. Stop all writers before a downgrade. Refuse removal of N05 once a background run exists. Only the N04 schema and clean databases are upgrade sources. The intermediate N05 candidate used disposable databases only.

## N06 · verified · learning pending

Code `2adacc1` · [review and evidence](learning/N06/review.md) · [learning handout](learning/N06/index.md). N06-F1 and N06-F2 independently confirmed fixed.

> Реализация. Добавить выбранные MD и календарь, ревизии, разрешённые корни, нормализацию и статус свежести.
>
> Приёмка. Отклонить выбор недоступного файла. Пустой и упавший календарь различаются. Отзыв подключения закрывает доступ.

Use explicit operator aliases on a dedicated read-only mount. No directory discovery. Normalize selected Markdown, JSON and a strict UTC event subset of ICS. Scope grants and revisions by workspace. Connect v2 readers without changing published demo contracts. Pin source versions at run creation, enforce revocation for queued work, in-flight results and history, then verify on synthetic fixtures.

The local owner grants a selected collection of up to sixteen Markdown files or one calendar, up to 256 KiB per file. New v2 source readers use opaque connection IDs. Version 1 keeps the frozen demo contracts. Markdown specifies explicit status and timestamp. Use its first body line as the task title pending N07. No private inputs or real models. Compare normalized collections, increment their revision on change and pin the version per reader. An explicit refresh or run creation reads the selection. Freshness expires after 24 hours. Filter meetings by UTC day. Unsupported recurrence fails the import.

Only the Linux API reads the mounted directory. The worker shares its allowlist and uses persisted revisions. Coordinate API and worker restarts after catalog changes. A disabled selection blocks access until restored. Before replacing the root, revoke existing connections. A revoke or DELETE is permanent for the grant. It cancels outstanding runs and clears affected outputs, Inbox items and source revision payloads in the same transaction. Input snapshots retain IDs, timestamps and revision numbers. Other connections, host files, technical records and backups remain. The local demo retains revision history until revocation or volume removal. Timed retention and backup policy remain necessary before private use.

Upgrade from N05 or start fresh. The unreleased intermediate N06 candidate used disposable databases only. Its earlier revoke receipts lack the current access timestamp and are not an upgrade source. No remote or deployment. N07 model profiles and budget controls are next.

## N07 · verified · learning pending

Code `b6885f2` · [review and evidence](learning/N07/review.md) · [learning handout](learning/N07/index.md). N07-F1 through N07-F5 independently confirmed fixed.

> Реализация. Добавить LangChain, Pydantic, профили моделей, резерв бюджета, ограничения шагов, редактированные трассы и fallback.
>
> Приёмка. Невалидный ответ даёт контролируемый исход. Два параллельных шага не расходуют одну квоту дважды.

Default to recorded responses. An opt-in local Ollama profile requires a background worker and operator-supplied weights. Freeze model identity, tariff, limits, prompt and output revisions per run. N06 snapshots continue without model calls. A mismatched contract returns explicit data with a warning. A downgrade that would discard N07 policies is refused.

Use LangChain Core with strict Pydantic validation. The model selects source indices and suggests titles. The engine owns identity, status, timestamps and references. Pack whole notes into 3072 bytes of JSON, merge explicit data for skipped notes in source order and apply the requested task limit last. Prefer the left title when branches paraphrase the same revision. Keep narrative separate from the factual brief.

Lock the run row in PostgreSQL for every reservation. A background reservation commits before contacting the provider. Unconfirmed calls still consume quota. Enforce run, node, elapsed time and optional fixed-price caps, including retries and a single repair. An unknown price prevents capped runs. Keep technical usage free of prompts and raw responses. Revocation hides usage and purges derived content. Timed retention is still pending.

Local synthetic verification only. No real weights, paid usage, model tools, external delivery or deployment. N08 daily brief is next.

## N08 · verified · learning pending

Code `b0777d1` · [review and evidence](learning/N08/review.md) · [learning handout](learning/N08/index.md).

> Реализация. Собрать список задач, правила сроков, устранение дублей, сводку с источниками, локальный Inbox.
>
> Приёмка. Контрольный вторник даёт одну A и встречу. Модель недоступна — видны проверяемые данные.

Use the frozen day at 09:00 UTC. Keep the strict waiting threshold before ranking. Deduplicate by source, item and revision. Compose version 2 sorts by earliest explicit due time, then longest waiting time and source identity. Apply the task cap after ranking. Keep meetings in chronological order independently of the task cap. A deadline equal to the briefing time is still due today.

Add read_notes@3 and extract_tasks@2 for optional timezone-qualified Markdown due_at. Retain the previous port schemas and preserve published contracts. The engine owns timestamps. The model still only selects notes and suggests titles. A failed model preserves explicit facts with partial status. The template permits a partial calendar failure and carries the pinned reason and last successful read. Required notes still fail closed.

Add an explicit local run mode for the single local workspace. Save the brief, narrative, source status and warnings in local_inbox in the same transaction as the step. One record per workspace, run and node. Separate runs can produce multiple entries on a given day. Keep dry_run behavior unchanged. The ordinary feed excludes the background test Inbox. Use a disposable Compose project for the synthetic daily demo.

Filter grants before paginating. Resolve only listed items against pinned revisions after checking access. Owner deletion removes the entry and its Inbox links. Step history remains. Source revocation also purges affected local entries. Keep summaries until owner deletion, revocation or disposal of the demo volume. Stop writers before schema rollback. Local runs, N08 graph contracts or stored due dates block the downgrade.

No automatic schedule, user-selectable zone, visual editor, real provider measurements, private data, production retention or external delivery. N09 scheduling and triggers are next.

## N09 · verified · learning pending

Code `7b7d88c` · [review and evidence](learning/N09/review.md) · [learning handout](learning/N09/index.md).

> Реализация. Добавить ручной запуск, расписание, зоны, догоняющий запуск и журнал пропусков.
>
> Приёмка. Проверить повторный и пропущенный час, сон ноутбука, совпадение двух планировщиков и паузу.

One schedule per workspace, workflow and schedule root ID. Create disabled by default. Default to Monday through Friday and catch-up enabled. Keep the published version pinned until explicitly changed. PATCH checks the revision. Replaying a command returns the original receipt. GET reads the current state. A manual trigger on a published graph supplies local time and zone without claiming an automatic occurrence. Prior requests without overrides keep 09:00 UTC.

The queue-enabled API owns the scheduler because it has the selected read-only mount. It uses the database clock and waits two seconds between idle scans. Claim a due row with FOR UPDATE SKIP LOCKED. The occurrence key includes intended local date, time, zone and transition policy, independent of version. Resolve folds to the first instant and gaps to the next valid instant. Freeze the event time, effective local day, selected calendar indices and matching deadline references during source capture. Store source data under the existing revision and revocation rules.

Save history, run, outbox and cursor in a single transaction. Record denied sources without creating a run. Within the first minute dispatch normally. After that, process only the latest missed slot up to and including two hours late if catch-up is enabled. Record earlier, expired and disabled misses. A policy-only change preserves the due slot. Pause prevents new automatic starts. On resume journal the paused dates without launching them. Changing the recurrence or version journals pending old slots as reconfigured. Already queued work keeps its snapshot.

Automatic runs use recorded model responses. Graphs with Inbox use explicit local delivery. Other graphs use dry_run. The weekly synthetic template maps fixture weekdays and wall times to the selected week. Connected files are read when a run is created. A catch-up does not reconstruct historical host files. Workspace-owned schedules and occurrence metadata persist for the lifetime of the local test database. Source revocation prevents future starts against that grant and removes linked content. No production retention, private pilot, external delivery or real model automation. Stop writers before rollback. Schedules or trigger snapshots block downgrade.

N10 visual editor is next. No frontend or live release is part of N09.

## N10 · Local visual editor

Owner selected decision A, the drafting table. Use React Flow with the versioned registry and preserve the original graph and layout as separate fields. Positive integer schemas can reference local definitions. Connected source nodes store a granted source ID. Keep client history in memory, limit it to 80 undo steps, and debounce saves by 550 ms. Retry an ambiguous save using its exact original command before writing newer changes. Require a deliberate conflict resolution on stale revisions. Validation supports an optional expected_revision query. Publication always checks its own revision and produces a local version only.

One editor publication key per workflow and revision prevents duplicate versions after a lost response and reload. Preserve large integer properties through BigInt and raw JSON number tokens. Refuse lossy edits if the runtime lacks exact token support. The optional compose.editor.yaml mounts a built web/dist read-only at the same origin. Serving /editor/ and the root redirect are conditional on index.html at API startup.

Open the last selected workflow for the tab, then the last selected workflow on the device. Fall back to the latest draft. In an empty workspace show a synthetic, unsaved Daily briefing with all nine nodes. New phone examples use a vertical layout. Persist graph coordinates but leave viewport, selection and local history out of the workflow. Recover a lost create receipt with the same command key before saving newer copy edits. Browser and API checks use a disposable Compose stack. See learning/N10/review.md for evidence and outstanding visual checks. No external publication, scheduling, model invocation or Inbox delivery is triggered by editing.

## N11 · Run Inspector

Use the existing same-origin event route for both JSON and SSE. SSE resumes strictly after the greater of the query cursor and Last-Event-ID. Read a fresh authorized batch per poll, release the connection before waiting and end explicitly after a terminal batch. The browser tracks sequence numbers within each run. Closing a viewer never cancels work.

The preview and replay commands persist receipts before execution. On startup and every ten seconds the API looks for unfinished manual dry runs created by these commands. A row lock serializes each step with retries and cancellation. Ordinary manual runs remain operator-controlled. The inspector records start and finish events together per completed manual step. Worker leases and retries still come from the queue's attempts table.

Replay pins the original workflow version and uses the verified synthetic snapshot, including recorded faults. Strip local delivery, add replay_of and recompute the input digest. Pre-model synthetic snapshots use the original recorded evaluator. Reject connected inputs, revoked sources and live profiles. Keep this boundary until separate approval and effect controls exist.

## N12 · Inbox approval and pilot

The optional approval belongs to a saved Inbox item. The original run keeps its completed status. The pending proposal holds the waiting state without reserving a worker. Dry runs and replay cannot create approval requests. Sample Inbox commands save synthetic data explicitly, use recorded model replies and resume unfinished steps through the same receipt-based recovery path as N11.

The personal owner may approve, return for edits or reject. Each proposal binds the original run, node, saved item, published version, grant, recipient and exact text. The 24-hour interval starts at submission. A new revision supersedes a pending or approved revision. The simulator locks the Inbox item and rechecks authorization, payload, grant, state and deadline before recording one simulated effect. No external transport or credentials exist for this action. Receipt rows contain IDs only. Deleting the underlying item removes proposal content, retaining a status-only audit trail.

Migration 0009 blocks downgrade with outstanding sample work, decision history or missing permissions. Stop API and workers before schema maintenance. In this single-owner local deployment the grant is workspace-scoped. Team identity and external delivery remain out of scope.

Keep the seven synthetic schedule checks separate from the owner pilot. The local CSV report accepts planned dates without outcomes. Count missed slots and report unknown costs explicitly. Agree on seven slots, usefulness criteria and a second workflow before a real pilot. See learning/N12/index.md.

## N13 · Portable templates and Daily Standup

Export published versions through a canonical v1 allowlist. Remap node IDs, remove reader bindings and validate the reconstructed graph before creating an independent draft. Require local grants for all connected slots. Keep activation and execution separate from import.

Daily Standup uses a deterministic NoteList → Brief step. Preserve the N12 note schemas and put explicit completion times in headings. Include completions in the rolling 24 hours ending at the run time, with current blockers and plans. Skip future and empty facts. Only a separate, reviewed proposal for one team can reach local simulation. Calendar access is unnecessary.

## N14 · Knowledge collections and Career Monitor

Treat explicit collection imports as local snapshots independent of file connectors. Grant access at creation within the authenticated local workspace. Lock the grant and collection through retrieval. Compute scores only over one materialized collection. Bound imports to 64 documents and 8192 characters per body. Use exact pgvector cosine scoring on 384 local hashed features plus lexical rank and a small bilingual alias list. No remote embedding service.

Changes advance the collection revision. Only changed documents receive new citation revisions. Delete superseded text, chunks and vectors transactionally. Keep revision events without historical document bodies. Revocation removes indexed content and the grant. Return current evidence on demand. Do not cache searches or drafts in command receipts.

Use the PostgreSQL 18 pgvector image in its own volume. Move the previous Alpine deployment by logical dump and restore before starting the N14 API. Preserve the original volume for rollback. Career Monitor accepts a profile for one request and produces local drafts only.

## N15 · Bounded Inbox agent

Attach a LangGraph evidence review to an existing local Inbox item via an explicit API command. The parent workflow keeps its final status. The child has a separate ID and uses the workflow run ID as its trace. Route deterministically between lexical search, hybrid fallback, citation lookup and optional N12 simulation. No free-form tools, provider calls or external delivery.

Persist the next tool, pending references and verified references in PostgreSQL. Reserve each attempt before invoking the tool under the shared run budget. Commit the simulated effect, event outcome and next checkpoint together. Unresolved simulation attempts require reconciliation. A collection revision change invalidates the review and clears its evidence. Revoking the grant removes the checkpoint. Sanitized events retain the run's spent budget.

## N16 · External integrations and Telegram delivery

Keep local simulation unchanged. Telegram is an opt-in live channel for an explicit approved Inbox message. Provider configuration comes from server environment variables only; the bot token and webhook secret never enter the database, browser, command receipts, events or template exports. The explicit `TELEGRAM_ALLOWED_CHAT_ID` allowlist is the owner-controlled destination binding. Incoming updates never establish or change an authorized destination. Verification reads `getMe` and `getWebhookInfo` and never overwrites an existing webhook.

Extend approval bindings with provider, destination and connection generation. Telegram live proposals require an enabled connection for the exact destination and a `telegram:<chat_id>` recipient; the extended payload hash covers provider, destination, connection generation, version, run, item, grant and exact text. Editing recipient or text supersedes the old revision. Disable, revoke, identity change or re-enable increments the generation, expires pending or approved Telegram approvals and cancels ready or retryable deliveries. Every create and attempt rechecks approval state, hash, expiry, sources, grant, allowlist, server switch and current connection generation.

Persist logical deliveries once per approval and provider, with durable numbered parts and safe status events. Split oversized text by UTF-16 limit without breaking Unicode. Send one part at a time outside a long database transaction: commit `sending` first, then record the provider outcome. Completed parts are never resent. HTTP 429 preserves `retry_after` and blocks early retry; connection failures before transmission are retryable; 4xx is permanent; send timeouts after transmission and 5xx are unknown. A stale sending lease recovers to unknown when a part was in flight or ready when the interruption happened before sending. Unknown outcomes require explicit reconciliation; do not claim exactly-once delivery. Retries remain explicit rather than unattended recurring delivery.

Use a webhook endpoint with secret verification, a 64 KiB body limit, strict update validation and durable `update_id` deduplication. Unsupported updates, unauthorized chats and unknown commands are recorded without message text. Opt-in local long polling shares the same processor, persists the update cursor and refuses to run when a webhook exists. The default deployment stays local and requires no token to start, test, edit or run workflows.

Migration 0013 adds connection, delivery, part, event, update and polling-state tables plus approval channel columns. Downgrade is refused while Telegram history or connections exist. Disabling or revoking never deletes Inbox history. Exported templates carry no channel bindings or credentials; reading or importing one grants no send permission.

See learning/N16/review.md for verification evidence and learning/N16/handoff.md for the review handoff. No deployment, public tunnel or unattended recurring real delivery is included.

N16 correction pass after independent review: authorize every reconcile and replay under source/inbox locks; keep only ID receipts in commands; scope attempt/reconcile receipts to the delivery and bind reconcile to an opaque per-part uncertainty token plus part index so delayed or replayed decisions cannot alter newer uncertainty; require runtime verification of the active bot identity before dispatch and fail closed on mismatch; prepare the transport client before final authorization, revalidate at a claim fence, preserve delivered part receipts and stop remaining parts; partition updates and polling cursors by verified bot identity, keep webhook processing out of polling watermarks, reset stale polling cursors after inactivity and enforce one active input mode; make revoke/verify/enable an explicit verified rebind path requiring fresh approval; expose real delivery state, history failures, exact uncertain parts and only valid UI actions; apply forward migration 0014 with a strict non-null live approval branch and compatibility backfill from 0013 history.

N16 second correction pass after re-review of d95177c: serialize each live dispatch per workspace with a PostgreSQL session advisory lock held across final authorization, transport invocation and outcome commit; competing revoke/disable/enable/verify, approval supersession, lease recovery, reconciliation and new attempts use try-lock and report `409 delivery_in_progress` instead of racing. The durable delivery row's `sending` status, lease and attempt token remain visible ownership; a failed `getMe`/invalid-credentials request blocks future work and expires approvals/cancels queued work without cancelling an active sending row or discarding its eventual delivered receipt (or unknown reconciliation token). Migration 0014 now archives unverifiable 0013 update IDs and shared webhook/poll cursor separately instead of attributing them to the current bot; forward migration 0015 archives and clears any existing 0014 live update/cursor state from already-upgraded installations so verified polling starts with no guessed offset. Legacy records remain available through the update history API.

N16 third correction pass after review of faa6033: combine the PostgreSQL advisory dispatch lock with a single-host OS file lock held by the live worker process across dispatch. A lost database session no longer releases dispatch exclusivity while the worker process is alive; real process death releases the OS file lock so recovery can proceed after lease expiry. The lock directory defaults to `<temp>/nexus-dispatch-locks` and supports `NEXUS_DISPATCH_LOCK_DIR`; Compose API mounts a writable tmpfs `/tmp` under its read-only root. Deployment is supported only for a single host/shared lock directory; multi-host locking is not provided or verified. No DB transaction is held across HTTP. Regression tests cover deterministic lost DB session with a paused live worker (recovery/reconcile/new attempt/revoke return in-flight/409, one send after release, receipt preserved) and actual child-process termination (lock released, recovery unknown → reconcile → one send).
