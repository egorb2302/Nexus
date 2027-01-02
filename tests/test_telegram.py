from collections.abc import Callable

import httpx
import pytest

from nexus import telegram
from nexus.telegram import (
    Client,
    Config,
    InvalidUpdate,
    MeResult,
    SendResult,
    parse_update,
    split_message,
)

TOKEN = "123456789:" + "A" * 35
CHAT = "424242"


def settings(**changes: object) -> Config:
    values: dict[str, object] = {
        "token": TOKEN,
        "allowed_chat_id": CHAT,
        "webhook_secret": "secret_value_1",
        "delivery_enabled": True,
        "polling_enabled": False,
    }
    values.update(changes)
    return Config(**values)  # type: ignore[arg-type]


def client(handler: Callable[[httpx.Request], httpx.Response], cfg: Config | None = None) -> Client:
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return Client(cfg or settings(), http)


def test_config_validation_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_ID", CHAT)
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "secret_value_1")
    monkeypatch.setenv("TELEGRAM_DELIVERY_ENABLED", "1")
    monkeypatch.setenv("TELEGRAM_POLLING_ENABLED", "1")
    cfg = telegram.config()
    assert cfg.token_valid and cfg.allowlist_valid and cfg.secret_valid
    assert cfg.delivery_enabled and cfg.polling_enabled
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "not a token")
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_ID", "chat")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "bad secret!")
    unsafe = telegram.config()
    assert not unsafe.token_valid and not unsafe.allowlist_valid and not unsafe.secret_valid


def test_split_message_preserves_content_and_unicode_limits() -> None:
    assert split_message("hello") == ["hello"]
    exact = "a" * 4096
    assert split_message(exact) == [exact]
    text = "😀" * 3000
    parts = split_message(text)
    assert "".join(parts) == text
    assert len(parts) == 2
    assert all(len(part.encode("utf-16-le")) // 2 <= 4096 for part in parts)
    long = ("line one\n" * 900) + "end"
    pieces = split_message(long)
    assert "".join(pieces) == long
    assert all(len(piece.encode("utf-16-le")) // 2 <= 4096 for piece in pieces)
    assert pieces[0].endswith("\n")
    with pytest.raises(ValueError):
        split_message("")


def test_send_success_and_plain_unicode_payload() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 77}})

    transport = client(handler)
    try:
        result = transport.send_message(CHAT, "Привет 😀\nExact text")
    finally:
        transport.close()
    assert result == SendResult("delivered", message_id=77, http_status=200)
    assert seen[0].url.path.endswith("/sendMessage")
    request_json = seen[0].read()
    assert b"sendMessage" not in request_json
    assert '"chat_id":"424242"' in request_json.decode()
    assert "Привет 😀\\nExact text" in request_json.decode()
    assert "parse_mode" not in request_json.decode()


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (
            429,
            {"ok": False, "error_code": 429, "parameters": {"retry_after": 13}},
            SendResult("retryable", error_code="rate_limited", http_status=429, retry_after=13),
        ),
        (
            400,
            {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"},
            SendResult("permanent", error_code="chat_not_found", http_status=400),
        ),
        (
            403,
            {
                "ok": False,
                "error_code": 403,
                "description": "Forbidden: bot was blocked by the user",
            },
            SendResult("permanent", error_code="bot_blocked", http_status=403),
        ),
        (
            403,
            {"ok": False, "error_code": 403, "description": "Forbidden: bot was kicked"},
            SendResult("permanent", error_code="chat_unavailable", http_status=403),
        ),
        (
            400,
            {"ok": False, "error_code": 400, "description": "Bad Request: message is too long"},
            SendResult("permanent", error_code="message_too_long", http_status=400),
        ),
        (
            401,
            {"ok": False, "error_code": 401, "description": "Unauthorized"},
            SendResult("permanent", error_code="invalid_credentials", http_status=401),
        ),
        (
            500,
            {"ok": False, "error_code": 500, "description": "Internal Server Error"},
            SendResult("unknown", error_code="telegram_server_error", http_status=500),
        ),
        (
            200,
            {"ok": True, "result": {}},
            SendResult("unknown", error_code="invalid_provider_response", http_status=200),
        ),
    ],
)
def test_send_error_classification(
    status: int, body: dict[str, object], expected: SendResult
) -> None:
    transport = client(lambda request: httpx.Response(status, json=body))
    try:
        assert transport.send_message(CHAT, "text") == expected
    finally:
        transport.close()


def test_send_timeout_before_vs_after_request_and_redaction() -> None:
    def connect_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("connect failed " + TOKEN, request=request)

    before = client(connect_timeout)
    try:
        result = before.send_message(CHAT, "text")
    finally:
        before.close()
    assert result == SendResult("retryable", error_code="connect_timeout")
    assert TOKEN not in str(result)

    def connect_error(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    offline = client(connect_error)
    try:
        assert offline.send_message(CHAT, "text") == SendResult(
            "retryable", error_code="connection_failed"
        )
    finally:
        offline.close()

    def read_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timed out " + TOKEN, request=request)

    ambiguous = client(read_timeout)
    try:
        result = ambiguous.send_message(CHAT, "text")
    finally:
        ambiguous.close()
    assert result == SendResult("unknown", error_code="request_timeout")
    assert TOKEN not in str(result)


def test_invalid_json_is_unknown_not_retryable() -> None:
    transport = client(lambda request: httpx.Response(200, content=b"not json"))
    try:
        result = transport.send_message(CHAT, "text")
    finally:
        transport.close()
    assert result == SendResult("unknown", error_code="invalid_provider_response", http_status=200)


def test_get_me_webhook_and_updates_redact_provider_details() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert TOKEN in str(request.url)
        if request.url.path.endswith("/getMe"):
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": {"id": 99, "is_bot": True, "username": "nexus_test_bot"},
                },
            )
        if request.url.path.endswith("/getWebhookInfo"):
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": {
                        "url": "https://private.example/hook/secret-path",
                        "pending_update_count": 3,
                    },
                },
            )
        return httpx.Response(409, json={"ok": False, "error_code": 409})

    transport = client(handler)
    try:
        me = transport.get_me()
        webhook = transport.get_webhook_info()
        conflict = transport.get_updates(None)
    finally:
        transport.close()
    assert me == MeResult(True, bot_id=99, username="nexus_test_bot", http_status=200)
    assert webhook.ok and webhook.has_webhook and webhook.pending_count == 3
    assert "private.example" not in str(webhook)
    assert (
        conflict.ok is False
        and conflict.error_code == "conflict_webhook"
        and conflict.http_status == 409
    )


def test_get_me_invalid_credentials() -> None:
    transport = client(
        lambda request: httpx.Response(
            401, json={"ok": False, "error_code": 401, "description": "Unauthorized"}
        )
    )
    try:
        result = transport.get_me()
    finally:
        transport.close()
    assert result.ok is False and result.error_code == "invalid_credentials"
    assert TOKEN not in str(result)


def test_parse_update_accepts_start_and_rejects_malformed_input() -> None:
    parsed = parse_update(
        {
            "update_id": 10,
            "message": {
                "chat": {"id": 424242},
                "text": "/start@nexus_test_bot hello",
            },
        }
    )
    assert parsed.chat_id == 424242 and parsed.command == "/start" and parsed.kind == "message"
    urgent = parse_update(
        {
            "update_id": 11,
            "message": {"chat": {"id": 424242}, "text": "/send@nexus_test_bot now"},
        }
    )
    assert urgent.command == "/send"
    assert parse_update({"update_id": 12, "callback_query": {}}).kind == "callback_query"
    invalids: tuple[object, ...] = (
        "text",
        {"message": {}},
        {"update_id": True, "message": {"chat": {"id": 1}}},
        {"update_id": -1},
        {"update_id": 1, "message": {"chat": {"id": 1}, "text": "x" * 4097}},
    )
    for invalid in invalids:
        with pytest.raises(InvalidUpdate):
            parse_update(invalid)
