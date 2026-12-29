import json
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
        '{"tasks":[]}',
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

    client = httpx.Client

    def fake(**kwargs: Any) -> httpx.Client:
        assert kwargs["trust_env"] is False
        return client(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(httpx, "Client", fake)
    if status == 200:
        assert generate("fixture", "Test", Narrative.model_json_schema(), 10) == Reply(
            '{"summary":"Test"}', 17, 5
        )
    else:
        with pytest.raises(TimeoutError if status == 429 else Unavailable):
            generate("fixture", "Test", Narrative.model_json_schema(), 10)
