import asyncio
import json
import time
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from nexus.engine import Outcome
from nexus.models import Narrative, Reply, Unavailable, generate, validated
from nexus.revisions import ModelOptions


@pytest.mark.parametrize(
    "data",
    [
        {"max_calls": 6},
        {"max_step_calls": 4},
        {"max_elapsed_seconds": 0},
        {"max_cost_micros": -1},
        {"max_calls": True},
        {"profile": "remote"},
        {"provider": "other"},
        {"api_key": "not-an-option"},
    ],
)
def test_limits_are_server_bounded(data: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ModelOptions.model_validate(data)


@pytest.mark.parametrize(
    "raw",
    [
        "not-json",
        '{"tasks":[{"index":0,"title":"A"},{"index":0,"title":"B"}]}',
        '{"tasks":[{"index":1,"title":"Wrong item"}]}',
        '{"tasks":[{"index":0,"title":" "}]}',
        '{"tasks":[{"index":0,"title":"Task","owner_hint":"x"}]}',
        '{"tasks":[{"index":0,"title":"Task","source_ref":{}}]}',
    ],
)
def test_response_cannot_reassign_inputs(raw: str) -> None:
    base = Outcome("succeeded", "tasks", [{"title": "Explicit"}])
    with pytest.raises(ValueError):
        validated("extract_tasks", raw, base)
    assert base.output[0]["title"] == "Explicit"


def test_title_only() -> None:
    original = {"title": "Original", "status": "waiting", "source_ref": {"item_id": "a"}}
    base = Outcome("succeeded", "tasks", [original])
    result = validated("extract_tasks", '{"tasks":[{"index":0,"title":"Summary"}]}', base)
    assert result.output == [{**original, "title": "Summary"}]
    assert original["title"] == "Original"


def test_select_grounded_tasks_without_inventing_assignments() -> None:
    candidates = [{"title": "Context"}, {"title": "Action", "source_ref": {"item_id": "B"}}]
    base = Outcome("succeeded", "tasks", candidates)
    result = validated("extract_tasks", '{"tasks":[{"index":1,"title":"Review"}]}', base)
    assert result.output == [{"title": "Review", "source_ref": {"item_id": "B"}}]
    assert validated("extract_tasks", '{"tasks":[]}', base).output == []


@pytest.mark.parametrize("status", [200, 404, 429])
def test_local_protocol(monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://ollama:11434/api/generate"
        payload = json.loads(request.content)
        assert not payload["stream"] and payload["format"] == Narrative.model_json_schema()
        assert "tools" not in payload
        return httpx.Response(
            status,
            json={
                "done": True,
                "prompt_eval_count": 17,
                "eval_count": 5,
                "response": '{"summary":"Test"}',
            },
        )

    client = httpx.AsyncClient

    def fake(**kwargs: Any) -> httpx.AsyncClient:
        assert kwargs["trust_env"] is False
        return client(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", fake)
    if status == 200:
        assert generate("fixture", "Test", Narrative.model_json_schema(), 10) == Reply(
            '{"summary":"Test"}', 17, 5
        )
    else:
        with pytest.raises(TimeoutError if status == 429 else Unavailable):
            generate("fixture", "Test", Narrative.model_json_schema(), 10)


def test_slow_stream_stops_at_total_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    class Trickle(httpx.SyncByteStream, httpx.AsyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            for byte in b'{"done":true,"response":"{}"}':
                time.sleep(0.02)
                yield bytes([byte])

        async def __aiter__(self) -> AsyncIterator[bytes]:
            for byte in b'{"done":true,"response":"{}"}':
                await asyncio.sleep(0.02)
                yield bytes([byte])

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=Trickle())

    transport = httpx.MockTransport(respond)
    sync, asynchronous = httpx.Client, httpx.AsyncClient
    monkeypatch.setattr(httpx, "Client", lambda **kw: sync(transport=transport, **kw))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: asynchronous(transport=transport, **kw))
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        generate("fixture", "Test", Narrative.model_json_schema(), 0.12)
    assert time.monotonic() - started < 0.5
