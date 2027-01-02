# Nexus

Nexus is a local-first workflow editor and automation engine for personal routines. Its first workflow turns notes and calendar events into a morning briefing with overdue follow-ups and the day’s meetings.

Build a graph in the browser, validate its connections, and publish an immutable version. The engine can run that version on a schedule and save the result to a local inbox. The examples use synthetic data and recorded model responses. No API key is required.

[Подробная инструкция на русском](README.ru.md) · [Example workflow](examples/daily.json) · [Design decisions](DECISIONS.md)

| What you can try | Where to start |
| --- | --- |
| Run a morning briefing with Python alone | [One-command demo](#try-a-briefing-in-one-command) |
| Edit a workflow, inspect a run and replay it safely | [Visual editor](#open-the-visual-editor) · [Run Inspector](#inspect-a-run) |
| Review the exact message and recipient before simulating delivery | [Inbox approvals](#review-a-simulated-delivery) |
| Opt in to real Telegram delivery and inspect receipts or reconciliation | [Telegram delivery](#telegram-delivery) |
| Import Daily Standup or export a workflow without local connections | [Portable templates](#portable-workflows-and-daily-standup) |
| Search a collection with citations and draft a job application | [Knowledge API and Career Monitor demo](#knowledge-collections-and-career-monitor) |
| Resume an evidence check after an API restart | [Bounded Inbox agent](#bounded-inbox-agent) |

Nexus currently runs locally for one owner. Delivery is simulated by default; live Telegram delivery is opt-in and requires credentials on the server. Career Monitor produces drafts and never submits applications.

## Try a briefing in one command

With Python 3.14 installed, run this from the repository root.

```sh
python -m nexus
```

The demo uses a fixed clock, synthetic notes and calendar entries, and recorded model responses. It runs without a database, third-party packages, or API keys. At 09:00 UTC on January 6, 2026, you should see task A waiting for 49 hours and a design review at 11:00. The demo prints the briefing without writing to the inbox.

To inspect the same fixture at a different time, request JSON.

```sh
python -m nexus --at 2026-01-06T10:01:00Z --json
```

## How the daily workflow works

The [daily graph](examples/daily.json) reads two sources in parallel branches. The 48-hour filter applies only to tasks. If the calendar is unavailable, the graph can still produce a partial briefing with a warning.

```mermaid
flowchart LR
    S[Schedule] --> N[Read notes] --> T[Extract tasks] --> W[Filter waiting]
    S --> C[Read calendar]
    W --> M[Merge]
    C --> M
    M --> D[Deduplicate] --> B[Compose brief] --> I[Inbox]
```

## Open the visual editor

**Upgrading a personal N13 installation?** Before the first N14 Compose start, leave the original database running, stop queue services and run `python scripts/upgrade_knowledge.py` from the repository root. This stops the API and logically copies schema 0009 into a fresh PostgreSQL 18 pgvector volume. It keeps the original Alpine volume. Starting Compose directly selects the new volume and can make old workflows appear missing. See the [upgrade and checks](learning/N14/review.md) for recovery. Fresh installations skip this step.

Use Node.js 24, npm, and Docker Compose with Linux containers. Run these commands from the repository root.

```sh
npm --prefix web ci --ignore-scripts --no-fund --no-audit
npm --prefix web run build
docker compose -f compose.yaml -f compose.editor.yaml --profile api up --build --wait api
```

Open [Nexus on localhost](http://127.0.0.1:3730/editor/). On an empty database, the editor opens **Daily briefing**.

1. Select **Filter waiting** and change the threshold from 48 to 24 hours.
2. Wait for **Saved**, then choose **Validate** to check the graph and its typed connections.
3. Choose **Publish** to create a local version. Publishing leaves execution and scheduling off.

If another tab saved a newer revision, choose **Save a copy** to keep your edits or **Reload** to use the newer draft.

Stop the editor and database while keeping the data volume.

```sh
docker compose -f compose.yaml -f compose.editor.yaml --profile api stop
```

## Inspect a run

Publish **Daily briefing**, open **Run Inspector**, select a published version and click **Dry run**. Select **Compose brief** to inspect the output, expand the source behind a task and check the recorded attempt. **Run events** follows the two branches through the merge. Closing the tab leaves execution running on the API.

**Replay** starts a separate dry run from the original version and synthetic inputs. It links back to the original and leaves the inbox untouched. Connected inputs and live models are excluded. Publish a second version after editing **Filter waiting**, then select **Compare versions** to see how the graph changed.

## Review a simulated delivery

Publish **Daily briefing** and open **Run Inspector**. Under **Sample Inbox**, pick a date from January 5–11, 2026 and choose **Create sample Inbox run**. This explicitly saves a synthetic briefing locally. Select **Review Inbox item**, then **Create proposal**.

Review the exact recipient and message, including spaces, tabs and line breaks. **Submit for approval** starts a 24-hour window for this revision. **Approve** enables a separate **Simulate send** action. It records a local receipt once. No external transport is configured by default. Editing the recipient or message requires a fresh decision. **Return for edits** allows revision and **Reject** preserves the original briefing.

The [seven-day rehearsal and pilot sheet](learning/N12/index.md) keep synthetic results separate from the owner's actual usefulness ratings. The personal pilot has not started.

## Telegram delivery

Nexus can deliver one approved Inbox message through a Telegram bot. Telegram is opt-in; without configuration, local simulations and all local workflows continue to work. The browser never receives the bot token. Credentials stay in an ignored local environment file or the server environment. Do not commit them.

### Server configuration

Supported variables, names only:

```text
TELEGRAM_BOT_TOKEN
TELEGRAM_ALLOWED_CHAT_ID
TELEGRAM_WEBHOOK_SECRET
TELEGRAM_DELIVERY_ENABLED
TELEGRAM_POLLING_ENABLED
```

For local Compose, put placeholders in an ignored `.local/telegram.env`, for example `TELEGRAM_BOT_TOKEN=<token>`, `TELEGRAM_ALLOWED_CHAT_ID=<numeric chat id>`, `TELEGRAM_WEBHOOK_SECRET=<random secret>`, `TELEGRAM_DELIVERY_ENABLED=1` and optionally `TELEGRAM_POLLING_ENABLED=1`. Pass the file with `docker compose --env-file .local/telegram.env ...`. Compose forwards the variables to the API. Keep `TELEGRAM_DELIVERY_ENABLED=0` to prepare the bot without allowing live sends.

`TELEGRAM_ALLOWED_CHAT_ID` is the explicit owner allowlist. Incoming Telegram messages, including `/start`, never bind or authorize a destination automatically. Disable or revoke the connection to stop sends; re-enabling creates a new connection generation and invalidates older approvals. After revocation, choose **Verify bot** again to enter the verified disabled state, then **Enable live delivery**; fresh approval is still required. Runtime bot credentials are checked against the verified bot identity before dispatch, and a changed bot fails closed until verified or enabled again.

### Approve and send

1. In **Run Inspector → Inbox approval → Telegram connection**, choose **Verify bot**. Nexus calls `getMe` and `getWebhookInfo`, stores the bot identity and reports whether a webhook already exists without overwriting it or discarding pending updates.
2. Choose **Enable live delivery** when a valid token, allowlist and server switch are present.
3. Create a proposal, choose **Telegram** as the delivery channel, review the bound destination and exact message, then **Submit for approval** and **Approve**.
4. Choose **Send via Telegram**. The delivery history shows the state, destination, attempts, parts, Telegram message IDs, HTTP status and safe error code. Repeating the click or replaying the API command never sends a delivered part again.
5. Choose **Disable Telegram** or **Revoke Telegram** to stop queued and ready work. Historical Inbox items and delivery records remain visible.

Messages up to 4096 UTF-16 code units are sent as one plain-text part. Larger approved text is split deterministically into numbered parts; each part has durable state and its own Telegram message ID. Completed parts are skipped on retry.

### Outcomes, retries and reconciliation

`ready` is authorized and waiting for an explicit attempt; `sending` is in progress; `delivered` stores a confirmed receipt. HTTP 429 records `retry_after` and blocks early retries. Connection failures before a request is sent are `retryable`. Telegram 4xx errors such as a blocked bot or unavailable chat are `permanent`. Timeouts after transmission may have reached Telegram, and 5xx responses are also ambiguous: Nexus records `unknown` and does not resend automatically. Each unknown part carries an opaque uncertainty token and part index; inspect the Telegram chat, then use **Mark delivered** or **Confirm not delivered** on that exact uncertainty in the history before attempting again. Stale or conflicting decisions are rejected. A stale `sending` lease is recovered to `unknown` when a send may have happened, or back to `ready` when it happened before transmission. Attempt and reconcile command receipts are scoped to the delivery and stored without message text.

Telegram `sendMessage` has no general exactly-once guarantee. Reconcile an unknown outcome instead of assuming a send did or did not happen. Live dispatch owns both a single-host OS file lock (`NEXUS_DISPATCH_LOCK_DIR`, default `<temp>/nexus-dispatch-locks`; Compose API mounts `/tmp` tmpfs) and a PostgreSQL advisory lock per workspace across final authorization, transport call and outcome commit. Competing revoke, disable, enable, verify, approval supersession, lease recovery, reconciliation or another attempt reports `409 delivery_in_progress` instead of racing. Losing the PostgreSQL session while the worker process is still alive does not release the OS file lock; actual process death releases it so recovery can proceed. This interprocess exclusion is supported on one host/shared lock directory only; multi-host dispatch requires shared filesystem locking (not provided/verified). A second request failing `getMe` blocks future work but preserves an active send and its receipt. See the [delivery limits and verification notes](learning/N16/review.md).

### Local polling and webhook

Set `TELEGRAM_POLLING_ENABLED=1` for local long polling. Polling is opt-in, verifies the active bot identity, shares the same durable update deduplication as the webhook, partitions deduplication and cursor state by verified bot identity, and refuses to start while `getWebhookInfo` reports a configured webhook. Webhook events never advance the polling cursor. After at least a week without updates, the polling offset resets safely so a randomly chosen lower update ID is not skipped. No public tunnel is created automatically.

The webhook endpoint is `POST /api/v1/integrations/telegram/webhook`. It requires the secret header expected by Telegram, validates a 64 KiB body limit, requires a verified bot identity, deduplicates `update_id` per verified bot durably and handles unsupported updates, unauthorized chats and rejected commands without storing message text. Only one input mode is active: polling mode rejects webhook requests, and polling refuses to run while a webhook is configured. To use a public webhook, explicitly configure a public HTTPS endpoint and call Telegram `setWebhook` with `secret_token` after checking existing webhook configuration.

### Database, revocation and recovery

Migration `0013` adds the Telegram connection, delivery, part, event, update and polling-state tables and extends approval bindings with the channel destination and connection generation. Forward migration `0014` tightens the all-or-null approval channel constraint, partitions Telegram update deduplication and polling cursors by verified bot identity, adds per-part uncertainty tokens, and moves unverifiable 0013 update/cursor history into separate legacy archive tables instead of attributing it to the current bot. Forward migration `0015` archives and clears existing live update/cursor state from already-upgraded 0014 installations so verified polling always starts without a guessed offset while preserving history. The API server applies migrations on start. Stop API and workers before a schema downgrade; downgrade is refused while Telegram or legacy history state exists. Source revocation prevents delivery attempts, and disabling a connection never deletes historical Inbox records. The full procedures and API contracts are in the [N16 walkthrough](learning/N16/index.md) and [handoff](learning/N16/handoff.md).

## What runs locally

| Component | Role |
| --- | --- |
| React, TypeScript, React Flow | Graph editing, keyboard controls, undo and redo, autosave, conflict recovery |
| Python, FastAPI, PostgreSQL | Node contracts, graph validation, draft revisions, published versions, execution records and inbox items |
| PostgreSQL full-text search and pgvector | Collection-scoped retrieval, revisioned citations and local similarity scoring |
| LangGraph | Bounded evidence checks, fallback search and recovery from PostgreSQL checkpoints |
| Celery and Redis | Optional background execution and recovery after worker interruptions |
| Model adapters | Recorded responses by default, structured output checks, retries, fallback and per-run budgets |

The editor setup starts the API and database only. Scheduling requires the optional queue configuration. The examples use synthetic data and local delivery. Real model weights have not been tested. Keep the API on loopback.

## Development checks

Install uv for the Python checks. The integration suite needs Docker. Run the browser checks after building the editor. They use an isolated database and a temporary local API. On Windows, the browser suite uses Edge.

```sh
uv run --locked python scripts/check.py
uv run --locked python -m pytest integration
npm --prefix web test
npm --prefix web run test:browser
```

## Portable workflows and Daily Standup

Open **Workflows → Templates → Preview Standup** or import the [example package](examples/standup.template.json). Keep **Sample input**, create a new draft and publish it. In **Run Inspector**, create a sample Inbox run and review the proposed message for one team. Delivery is simulated locally.

Use **Download JSON** on a published version. The v1 package keeps the graph, layout and source requirements. It omits the workflow name, local source IDs, grants, schedules, runs and messages. On another installation choose **Import JSON** (up to 256 KiB), bind the required sources and create a draft. Installation never publishes or activates it.

Standup reads the first line of each authorized project note. A done note needs a dated heading such as `# Done: 2026-01-06T08:00:00Z Published checklist` within the preceding 24 hours. Waiting notes headed `# Plan: …` become plans. Other current waiting notes become blockers. See the [transfer exercise](learning/N13/index.md) for connected runs.

## Knowledge collections and Career Monitor

Run `uv run --locked python scripts/demo_knowledge.py` for a disposable PostgreSQL and API exercise. It compares lexical and hybrid retrieval, resolves citations, creates a local application draft, and checks deletion and access revocation.

The local API accepts bounded JSON collections of notes or vacancies. A search targets one granted collection. Hybrid ranking combines PostgreSQL text search with pgvector cosine similarity on locally hashed features and a small alias dictionary. Each citation identifies a document revision and excerpt. Career Monitor matches explicit skills, groups duplicate openings and lists gaps. No external model or application submission is involved. See the [API exercise](learning/N14/index.md).

## Bounded Inbox agent

Run `uv run --locked python scripts/demo_agent.py` with Docker. The disposable demo stops one agent at its budget, restarts the API after another agent's first search, resumes the check and restarts again after a simulated delivery.

The local API starts an agent for an existing Inbox item. It searches one authorized collection lexically, falls back to hybrid retrieval if needed and checks that each citation still resolves. This deterministic policy makes no model calls. The agent checks availability of evidence, leaving factual review to the owner.

Each agent has its own ID and a shared workflow trace. All agents on the same run share a ceiling of ten tool attempts. Simulation requires an explicitly supplied approval for the exact message and recipient. An interrupted simulation stops for reconciliation. See the [API walkthrough](learning/N15/index.md) and [verification notes](learning/N15/review.md).

## Further reading

- [Russian guide](README.ru.md) covers the individual demos, API calls, queue setup and scheduling.
- [Project specification](SPEC.md) describes the longer-term plan in Russian.
- [Editor walkthrough](learning/N10/index.md) and [Run Inspector exercise](learning/N11/index.md) cover the local interface.
