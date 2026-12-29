# N02 · verification record

2026-12-29 · [SPEC.md](../../SPEC.md) v0.1 · local branch `agent/codex-nexus`. Code `8c68b60`. Synthetic graph definitions only. Zero provider calls and no delivery or execution.

## Independent review

Initial range `54bddcc..0b0270b`. Both examples passed. The reviewer independently checked unknown port, incompatible type, multiple triggers, N01 CLI, Compose configuration and diff whitespace. F1 medium, no high or critical findings. OpenAPI lacked the 400 and 500 response schemas. Invalid encoding returned an unhelpful generic error.

Fix range `0b0270b..8c68b60`. Three regression checks failed before the change. Invalid encoding now returns 400 with `invalid_body`. Malformed JSON returns 422 with `invalid_graph`. Both identify the body. The validation route documents 400, 422 and 500 as `Problem`.

Independent confirmation at `8c68b60` closed F1. The fresh reviewer confirmed both error paths and the three OpenAPI entries. No open N02 findings.

## Reproduction

| Check | Observed |
|---|---|
| `uv run --locked python scripts/check.py --compose` | Exit 0. Ruff, strict mypy and 45 tests passed. API and demo images built. N01 demo JSON matched Windows for Tuesday and Sunday. |
| `uv sync --locked --offline --no-build` then `uv run --locked --offline --no-build python scripts/check.py` | Exit 0 in a clean local clone using cached wheels, 45 passed. |
| [Windows and Compose HTTP checks](../../README.ru.md#n02--проверка-графа) | Windows Uvicorn and Docker loopback port 3730. Both health checks and discovery succeeded. Ten node contracts. OpenAPI contains 200, 400, 422 and 500. Both servers stopped after verification. |
| [Control](../../examples/brief.json) | HTTP 200, start → extract → brief → save. The test reads the original JSON from SPEC.md and checks fixture equality. |
| [Two sources](../../examples/morning.json) | HTTP 200, both calendar and waiting precede join. |
| Change first destination to `extract.bad` or `brief.tasks`, or add a second trigger | HTTP 422, respectively `unknown_port`, `incompatible_type` and `multiple_triggers`, on both servers. |
| Send malformed JSON or a single byte FF as application/json | HTTP 422 and 400 respectively on both servers. |

Additional [automated cases](../../tests/test_graph.py) cover ID uniqueness, versions, closed config, provenance, source references, required and exclusive inputs, disconnected nodes, cycles, width, the 25-node boundary and error paths. No forced live 500. No authorization, storage, execution, timing, paid model or external effect was tested. Learning remains pending.
