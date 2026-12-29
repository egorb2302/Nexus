# N01 · verification record

2026-12-29, local branch `agent/codex-nexus`. Input [SPEC.md](../../SPEC.md) v0.1, commit `b26cf25`. [Design review decisions](../../DECISIONS.md). Synthetic week `synthetic-2026-W02-v1`, model `recorded-titles-v1`. No provider requests, keys or charges.

## Independent review

- Spec-only. Proceed with N01. Six later ambiguities recorded in the decision log. For N01 require an input-sensitive oracle and separate initial setup from offline execution.
- Implementation `b26cf25..18ee1e5`. Independent reviewer confirmed the reference day, Sunday, equivalent UTC offsets and rejection of missing offsets and out-of-week dates. Two low findings. No critical, high or medium findings.
- F1. Python accepted malformed timestamps including `+00:60` and an arbitrary separator. Validate the timestamp shape and offset before parsing.
- F2. Flooring elapsed hours obscured the strict waiting threshold. Show hours, minutes and seconds.
- Fix range `18ee1e5..0f87913`. Three assertions failed against the original implementation. Both malformed inputs now exit 2. At 10:01 UTC the second task shows `48h 01m 00s`. Tests also assert full meeting provenance.

Fresh independent confirmation of `18ee1e5..0f87913` passed. F1 and F2 closed. The reviewer checked three invalid timestamps, equivalent offsets on two days, and the transition at 10:00:00, 10:00:01 and 10:01 UTC. No open N01 findings.

## Reproduction at 0f87913

| Command | Observed |
|---|---|
| `uv run --locked python scripts/check.py --compose` | Exit 0. Ruff format and lint, strict mypy and 15 pytest cases passed. Compose config and image build passed. Local and container JSON matched after newline normalization at 09:00 UTC on Jan 6 and 11. |
| `uv run --locked --offline --no-build python scripts/check.py` | Exit 0 in a clean local clone using cached wheels. 15 passed. |
| `python -m nexus` | Tuesday 09:00 UTC. One A waiting 49 hours, one 11:00 meeting. |
| `python -m nexus --at 2026-01-06T10:01Z` | A and B, one meeting. |
| `python -m nexus --at 2026-01-12T00:00Z` | Exit 2. Outside synthetic week. |

Windows Python 3.14.0, uv 0.12.17, Docker Compose 5.1.1, Linux Python 3.14.11. The runtime has no third-party dependency. Initial image and developer tool acquisition can require network access.

N01 covers a preview only. It does not evaluate model quality, persist an Inbox, run a graph or provide evidence for the personal pilot. The exercise remains pending.
