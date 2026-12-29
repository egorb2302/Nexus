# N07 · verification record

2026-12-29 · [SPEC.md](../../SPEC.md) v0.1 · branch `agent/codex-nexus` · tested code `b6885f2f9fb1e454eaf15edf7b6e69dfd205bfa4`. Personal local project. All inputs were synthetic. No external delivery, model downloads, real inference or spend.

## Acceptance

- [Parallel reservation](../../integration/test_models.py) synchronized two PostgreSQL transactions on the final available call. One reserved it, the other got `model_call_limit`. The ledger had one unconfirmed row. A lost worker did not free the slot.
- [Invalid response](../../integration/test_models.py) produced exactly one repair. A second invalid response returned partial with a warning and preserved task A and the Design review meeting. Replaying execution kept call counts stable. The usage response contained neither the original checklist text nor the meeting title.
- A simulated provider priced at 6 millionths of a dollar per call under a cap of 10 received one request. The next was denied. The ledger recorded 31 tokens and an estimated cost of 6. A capped run with unknown price was rejected. An uncapped unpriced profile returned an unknown estimate.
- [Clean checkout](../../scripts/check.py) passed `uv sync --locked --offline --no-build` from the local cache and `uv run --locked --offline --no-build python -u scripts/check.py --compose`. Ruff formatting and lint, strict mypy on 48 files, 92 local tests and 52 isolated PostgreSQL tests passed. API and demo images built. The local and Compose CLI outputs matched for January 6 and 11 at 09:00 UTC. Docker builds may need network access.

## Local HTTP checks

The [five-run demo](../../scripts/demo_models.py) ran against the rebuilt API and a fresh PostgreSQL volume at `b6885f2`. Every run used zero provider calls and had zero estimated cost.

| Scenario | Run ID | Result | Recorded attempts |
|---|---|---|---|
| Normal | `4e8c9a83-0951-4a70-9949-bc06638b8897` | succeeded | 2 |
| Repair | `6881bdfb-3c88-4f2e-84f8-9c4e2dbca033` | succeeded | 3 |
| Invalid twice | `27ae9e71-1fba-4bfc-9333-4429fe69ea37` | partial | 3 |
| Unavailable | `765eca5d-0cdc-4735-813a-5a4b59faa599` | partial | 2 |
| One call allowed | `11c5ea45-7ba1-45b8-bdad-dd4e516d8aa5` | failed | 1 |

## Compatibility and recovery

- Upgraded the N06 database from `2adacc1` on schema 0005 to `ac90ddd` on 0006 with queued run `8e38fbed-ca97-458a-b419-c9a9537f8726`. The same key returned the original run. It finished all nine steps, wrote one Inbox entry and acquired no model calls. The final patch left the migration unchanged.
- [Worker restart](../../scripts/restart.py) at `b6885f2` recovered run `436c13d8-2451-4ae9-aadd-28a2665f6765`. One message waited after seven seconds without a worker. Eight committed steps survived. Nine steps finished with ten attempts, two simulated model calls and one Inbox entry. A second run advanced after 10.2 seconds during a local stall.
- [Selected files](../../scripts/demo_sources.py) at `b6885f2` produced one task and one meeting in nine steps for `c1ac8d60-8d5c-4425-b43d-2e5673b98040`. Revocation denied access to history including usage and blocked a new run. The temporary stacks and database volumes were removed.

## Independent review

| ID | Severity | Reproduced issue and correction |
|---|---|---|
| F1 | Medium | A slow stream could consume the step deadline. Bound the total asynchronous HTTP operation and leave three seconds for persistence. Tested a trickling response and a slow provider near lease expiry. |
| F2 | Medium | Different generated titles for one revision broke the join. Keep the left title and still reject conflicting status. |
| F3 | Medium | Requiring one title per input forced context-only notes into the task list. Accept unique ordered source indices and validate the mapping on the server. |
| F4 | Medium | Two notes exceeding the combined context prevented even one fitting candidate from being processed. Pack complete notes and preserve explicit fallback for omissions. Both task-limit cases now make one call and report partial coverage. |
| F5 | Low | The snapshot used stale revision labels without checking them. Pin prompt and schema revision 2. A mismatch on either returns a controlled partial result with zero calls. |

Independent review of `21a94f6..bf8aea1` raised F1–F3. Their regressions were reproduced before correction. A fresh review of `bf8aea1..ac90ddd` confirmed closure and raised F4–F5. Four regression cases failed before the second patch and passed after it. Independent read-only confirmation of `ac90ddd..b6885f2` closed both remaining findings with a ship verdict. The lead ran the tests.

## Boundaries

The Ollama Compose overlay passed configuration validation. The adapter used simulated HTTP responses. Model quality, actual latency, weights and provider billing remain unverified. Price is an optional fixed estimate per request. Unconfirmed reservations count even if the worker stopped before sending. Model tools remain unavailable. Raw input and output are excluded from technical call records. Technical metadata remains until volume removal in this synthetic setup. No private pilot or timed retention. The [hands-on exercise](index.md) remains pending.
