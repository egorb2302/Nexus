# Nexus

Nexus is a local-first workflow editor and automation engine for personal routines. Its first workflow turns notes and calendar events into a morning briefing with overdue follow-ups and the day’s meetings.

Build a graph in the browser, validate its connections, and publish an immutable version. The engine can run that version on a schedule and save the result to a local inbox. The examples use synthetic data and recorded model responses. No API key is required.

[Подробная инструкция на русском](README.ru.md) · [Example workflow](examples/daily.json) · [Design decisions](DECISIONS.md)

| What you can try | Where to start |
| --- | --- |
| Run a morning briefing with Python alone | [One-command demo](#try-a-briefing-in-one-command) |
| Edit a workflow, inspect a run and replay it safely | [Visual editor](#open-the-visual-editor) · [Run Inspector](#inspect-a-run) |
| Review the exact message and recipient before simulating delivery | [Inbox approvals](#review-a-simulated-delivery) |
| Import Daily Standup or export a workflow without local connections | [Portable templates](#portable-workflows-and-daily-standup) |
| Search a collection with citations and draft a job application | [Knowledge API and Career Monitor demo](#knowledge-collections-and-career-monitor) |
| Resume an evidence check after an API restart | [Bounded Inbox agent](#bounded-inbox-agent) |

Nexus currently runs locally for one owner. Delivery is simulated. Career Monitor produces drafts and never submits applications.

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

Review the exact recipient and message, including spaces, tabs and line breaks. **Submit for approval** starts a 24-hour window for this revision. **Approve** enables a separate **Simulate send** action. It records a local receipt once. No external transport is configured. Editing the recipient or message requires a fresh decision. **Return for edits** allows revision and **Reject** preserves the original briefing.

The [seven-day rehearsal and pilot sheet](learning/N12/index.md) keep synthetic results separate from the owner's actual usefulness ratings. The personal pilot has not started.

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
