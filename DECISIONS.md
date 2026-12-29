# Nexus · local engineering log

## 2026-12-29 · kickoff

Egor activated the personal project. Empty directory, no previous checkout, remote or release. The original owner document and the vault copy match byte for byte. The baseline is SPEC.md at b26cf25. Its historical deferred status predates activation. Keep progress here and preserve the original.

### N01 · verified · learning pending

Code `0f87913` · [review and evidence](learning/N01/review.md) · [learning handout](learning/N01/index.md). The initial CLI needed stricter timestamp validation and exact elapsed time. The independent recheck closed both findings. Next milestone is N02, node types and graph validation.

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
