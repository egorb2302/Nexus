# N13 local verification

Baseline `abeb913`. Local personal scope, synthetic fixtures only. See the [walkthrough](index.md) and [portable example](../../examples/standup.template.json).

## Transfer between clean installations

Two disposable Compose projects started with empty workflow lists and separate PostgreSQL volumes. The first installed the built-in Standup with the review fixture, published it and exported the published version. The second installed that JSON after the first project was removed. It supplied a new notes grant for the deadline fixture. Both ran the same engine for 2026-01-06 in local mode.

| Installation | Grant alias | Single Inbox title |
| --- | --- | --- |
| nexus-test-f58e3934f3 | review | Check the prototype |
| nexus-test-87887b85fb | deadline | Confirm the prototype |

Each result referenced only its local source. Neither export contained the source UUID, sourceRef, workflow name or note title. Both stacks and test volumes were removed. The checked-in package round-tripped through the live local preview endpoint. No human recipient has performed acceptance yet.

## Checks

- Ruff formatting and lint, mypy on 73 files, 139 Python unit tests, 106 PostgreSQL integration tests, production web build, 17 web unit tests and 11 Playwright cases passed. The browser suite ran on a disposable API with the local source and migrations mounted. Draft recovery and publication also passed the browser round trip.
- Comparing the registry at `abeb913` with the current catalog excluding Standup yielded matching schemas for all 18 prior node registrations. The regression test pins both note payload schemas. Existing note frontmatter is unchanged.
- Standup tests cover the time window, future blockers, empty headings, duplicate facts, project-only input, source revocation, replay, owner approval, single target and local simulation. The web regression covers a local date that differs from UTC.
- Templates was captured at 320, 375, 1280, 1440 and 1920 px. Independent visual confirmation passed after restoring the visible revision number, reserving preview space and adding import repair guidance. The 375 px approval view showed all three actions.
- Local editor HTTP 200 on loopback 3730. API and database healthy. The sample action uses synthetic input. Connected runs use the local API.

## Scope

No remote push, deployment, paid provider call, external delivery or private data. The owner exercise, real pilot and human transfer check remain pending. The earlier N10 raw F2 and G1 findings remain open for release.
