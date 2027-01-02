import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import cast
from uuid import UUID, uuid4

import httpx
import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from nexus import approvals, deliveries, telegram
from nexus.api import app
from nexus.database import DEMO_SPACE, StorageError, database
from nexus.execution import Execution
from nexus.registry import catalog
from nexus.revisions import Document, Publish, StartRun
from nexus.storage import Store
from nexus.telegram import (
    MeResult,
    SendResult,
    UpdatesResult,
    WebhookResult,
)
from nexus.templates import InstallTemplate, install_template

from .test_daily import daily, item
from .test_execution import command, request
from .test_sources import connect

TOKEN = "123456789:" + "A" * 35
CHAT = "424242"
SECRET = "webhook_secret_1"


class FakeClient:
    def __init__(
        self,
        *,
        send_results: list[SendResult] | None = None,
        me: MeResult | None = None,
        webhook: WebhookResult | None = None,
        updates: list[Document] | None = None,
        on_send: Callable[[str, str], None] | None = None,
    ) -> None:
        self.send_results = list(send_results or [])
        self.me = me or MeResult(True, bot_id=9071958699, username="nexusgithub_bot")
        self.webhook = webhook or WebhookResult(True, has_webhook=False)
        self.updates = list(updates or [])
        self.on_send = on_send
        self.sends: list[tuple[str, str]] = []
        self.sent: list[tuple[str, str, int]] = []
        self.offsets: list[int | None] = []
        self.closed = 0
        self.webhook_checks = 0

    def send_message(self, chat_id: str, message: str) -> SendResult:
        self.sends.append((chat_id, message))
        if self.on_send is not None:
            self.on_send(chat_id, message)
        if self.send_results:
            result = self.send_results.pop(0)
        else:
            result = SendResult("delivered", message_id=5000 + len(self.sends), http_status=200)
        if result.status == "delivered" and result.message_id is not None:
            self.sent.append((chat_id, message, result.message_id))
        return result

    def get_me(self) -> MeResult:
        return self.me

    def get_webhook_info(self) -> WebhookResult:
        self.webhook_checks += 1
        return self.webhook

    def get_updates(self, offset: int | None) -> UpdatesResult:
        self.offsets.append(offset)
        return UpdatesResult(True, updates=tuple(self.updates), http_status=200)

    def close(self) -> None:
        self.closed += 1


def clear_telegram() -> None:
    with database().begin() as conn:
        conn.execute(text("DELETE FROM integration_connections"))
        conn.execute(text("DELETE FROM external_deliveries"))
        conn.execute(text("DELETE FROM telegram_updates"))
        conn.execute(text("DELETE FROM telegram_poll_state"))
        conn.execute(
            text(
                """DELETE FROM commands WHERE operation LIKE 'telegram-%'
                   OR operation LIKE 'delivery:%' OR operation LIKE 'delivery-%'"""
            )
        )


@pytest.fixture(autouse=True)
def clean_telegram_tables() -> object:
    clear_telegram()
    yield
    clear_telegram()


def install(
    monkeypatch: pytest.MonkeyPatch,
    *,
    fake: FakeClient | None = None,
    token: str = TOKEN,
    allowed: str = CHAT,
    delivery_enabled: str = "1",
    secret: str = SECRET,
    polling: str = "0",
) -> FakeClient:
    client = fake or FakeClient()
    values = {
        "TELEGRAM_BOT_TOKEN": token,
        "TELEGRAM_ALLOWED_CHAT_ID": allowed,
        "TELEGRAM_WEBHOOK_SECRET": secret,
        "TELEGRAM_DELIVERY_ENABLED": delivery_enabled,
        "TELEGRAM_POLLING_ENABLED": polling,
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(telegram, "transport", lambda settings: client)
    return client


def verify_enable() -> Document:
    verified = request("integrations/telegram/verify", {"idempotency_key": uuid4().hex}).json()
    assert verified["status"] == "disabled"
    enabled = request("integrations/telegram/enable", {"idempotency_key": uuid4().hex}).json()
    assert enabled["status"] == "enabled"
    return cast(Document, enabled)


def inbox() -> str:
    run = daily()
    assert command(run, "execute") in {"partial", "succeeded"}
    return item(run)


def telegram_proposal(
    root: str,
    text: str = "Synthetic Telegram delivery",
    *,
    recipient: str | None = None,
    destination: str = CHAT,
    previous_id: str | None = None,
    key: str | None = None,
) -> Document:
    body: Document = {
        "idempotency_key": key or uuid4().hex,
        "recipient": recipient or f"telegram:{destination}",
        "text": text,
        "provider": "telegram",
        "destination": destination,
    }
    if previous_id is not None:
        body["previous_id"] = previous_id
    return cast(Document, request(f"{root}/approvals", body).json())


def approve(row: Document, name: str = "approve") -> Document:
    return cast(
        Document,
        request(
            f"approvals/{row['id']}/decision",
            {
                "decision": name,
                "payload_hash": row["payload_hash"],
                "idempotency_key": uuid4().hex,
            },
        ).json(),
    )


def create_delivery(approval: Document, key: str | None = None, status: int = 201) -> Document:
    return cast(
        Document,
        request(
            f"approvals/{approval['id']}/deliveries",
            {"idempotency_key": key or uuid4().hex},
            status,
        ).json(),
    )


def attempt(delivery: Document, key: str | None = None) -> Document:
    return cast(
        Document,
        request(
            f"deliveries/{delivery['id']}/attempt",
            {"idempotency_key": key or uuid4().hex},
        ).json(),
    )


def test_missing_credentials_keep_simulation_and_local_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch, token="", allowed="", secret="", delivery_enabled="0")
    status = request("integrations/telegram/status").json()
    assert status["configured"] is False and status["status"] == "not_configured"
    assert status["destination"] is None and status["bot"] is None
    request("integrations/telegram/verify", {"idempotency_key": "verify"}, 409)
    root = inbox()
    row = request(
        f"{root}/approvals",
        {"recipient": "owner@example.test", "text": "Still simulated", "idempotency_key": "sim"},
    ).json()
    request(
        f"{root}/approvals",
        {
            "idempotency_key": "bad",
            "recipient": f"telegram:{CHAT}",
            "text": "x",
            "provider": "telegram",
            "destination": CHAT,
        },
        409,
    )
    approved = approve(row)
    simulated = request(
        f"approvals/{approved['id']}/simulate",
        {"payload_hash": approved["payload_hash"], "idempotency_key": "simulate"},
    ).json()
    assert simulated["status"] == "simulated" and fake.sends == []


def test_verify_invalid_credentials_redacts_token(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install(
        monkeypatch,
        fake=FakeClient(me=MeResult(False, error_code="invalid_credentials", http_status=401)),
    )
    response = request("integrations/telegram/verify", {"idempotency_key": "verify"}, 502)
    assert response.json()["code"] == "invalid_credentials"
    assert TOKEN not in response.text
    status = request("integrations/telegram/status")
    assert status.json()["status"] == "unverified" and TOKEN not in status.text
    assert fake.webhook_checks == 0


def test_full_live_delivery_receipts_duplicates_and_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch)
    state = verify_enable()
    assert state["destination"]["chat_id"] == CHAT
    assert state["bot"]["username"] == "nexusgithub_bot"
    root = inbox()
    proposal = telegram_proposal(root, "Exact synthetic message")
    approved = approve(proposal)
    request(
        f"approvals/{approved['id']}/decision",
        {
            "decision": "approve",
            "payload_hash": approved["payload_hash"],
            "idempotency_key": "replay-decision",
        },
        409,
    )
    request(
        f"approvals/{approved['id']}/simulate",
        {"payload_hash": approved["payload_hash"], "idempotency_key": "wrong"},
        409,
    )
    first = create_delivery(approved, "create")
    assert first["status"] == "ready" and len(first["parts"]) == 1
    assert first["destination_chat_id"] == CHAT
    assert first["parts"][0]["text"] == "Exact synthetic message"
    assert create_delivery(approved, "create")["id"] == first["id"]
    assert create_delivery(approved, "other-key")["id"] == first["id"]
    with database().connect() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM external_deliveries WHERE approval_id=:id"),
                {"id": UUID(approved["id"])},
            )
            == 1
        )
    delivered = attempt(first, "attempt")
    assert delivered["status"] == "delivered" and delivered["attempts"] == 1
    assert delivered["http_status"] == 200 and delivered["completed_at"]
    part = delivered["parts"][0]
    assert part["status"] == "delivered" and part["provider_message_id"] == 5001
    assert part["sent_at"] and part["attempts"] == 1
    assert fake.sends == [(CHAT, "Exact synthetic message")]
    replay = attempt(first, "attempt")
    assert replay["status"] == "delivered" and replay["parts"][0]["provider_message_id"] == 5001
    assert create_delivery(approved, "create")["status"] == "delivered"
    assert create_delivery(approved, "new-key")["status"] == "delivered"
    assert len(fake.sends) == 1
    history = request(f"{root}/deliveries").json()
    assert [row["id"] for row in history] == [first["id"]]
    assert request(f"deliveries/{first['id']}").json()["status"] == "delivered"
    assert all(
        TOKEN not in response.text
        for response in (
            request("integrations/telegram/status"),
            request(f"deliveries/{first['id']}"),
            request(f"{root}/approvals"),
        )
    )


def test_unauthorized_destination_and_destination_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch)
    verify_enable()
    root = inbox()
    request(
        f"{root}/approvals",
        {
            "idempotency_key": "bad-destination",
            "recipient": "telegram:999",
            "text": "Synthetic",
            "provider": "telegram",
            "destination": "999",
        },
        409,
    )
    request(
        f"{root}/approvals",
        {
            "idempotency_key": "mismatch",
            "recipient": "owner@example.test",
            "text": "Synthetic",
            "provider": "telegram",
            "destination": CHAT,
        },
        422,
    )
    approved = approve(telegram_proposal(root, "Destination bound"))
    delivery = create_delivery(approved)
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_ID", "999")
    result = attempt(delivery)
    assert result["status"] == "cancelled"
    assert result["error_code"] == "destination_not_authorized"
    assert fake.sends == []
    assert request(f"{root}/approvals").json()[0]["status"] == "expired"


def test_approval_expiration_and_superseding_edit(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install(monkeypatch)
    verify_enable()
    first_root = inbox()
    proposal = telegram_proposal(first_root, "Will expire")
    approved = approve(proposal)
    with database().begin() as conn:
        conn.execute(
            text("UPDATE approvals SET expires_at=clock_timestamp() WHERE id=:id"),
            {"id": UUID(approved["id"])},
        )
    response = request(
        f"approvals/{approved['id']}/deliveries", {"idempotency_key": "expired"}, 409
    )
    assert response.json()["code"] == "approval_expired"
    second_root = inbox()
    second = approve(telegram_proposal(second_root, "Original text"))
    delivery = create_delivery(second)
    replacement = telegram_proposal(
        second_root,
        "Changed text",
        previous_id=second["id"],
        key="replacement",
    )
    assert replacement["revision"] == 2 and replacement["status"] == "pending"
    result = attempt(delivery)
    assert result["status"] == "cancelled" and result["error_code"] == "approval_superseded"
    assert fake.sends == []


def test_revocation_before_dispatch_and_while_queued(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(
        monkeypatch,
        fake=FakeClient(
            send_results=[
                SendResult(
                    "retryable",
                    error_code="rate_limited",
                    http_status=429,
                    retry_after=30,
                )
            ]
        ),
    )
    verify_enable()
    root = inbox()
    queued = create_delivery(approve(telegram_proposal(root, "Queued")))
    ready = create_delivery(approve(telegram_proposal(inbox(), "Not started")))
    limited = attempt(queued)
    assert limited["status"] == "retryable" and limited["next_attempt_at"]
    revoked = request("integrations/telegram/revoke", {"idempotency_key": "revoke"}).json()
    assert revoked["status"] == "revoked" and revoked["destination"] is None
    for row in (queued, ready):
        current = request(f"deliveries/{row['id']}").json()
        assert current["status"] == "cancelled" and current["error_code"] == "connection_revoked"
        assert attempt(current)["status"] == "cancelled"
    assert len(fake.sends) == 1
    history = request(f"{root}/approvals").json()
    assert history[0]["status"] == "expired"
    assert any(
        event["status"] == "cancelled"
        for event in request(f"deliveries/{queued['id']}").json()["events"]
    )


def test_concurrent_attempts_send_once(monkeypatch: pytest.MonkeyPatch) -> None:
    started = Event()
    release = Event()

    def hold(chat_id: str, message: str) -> None:
        started.set()
        assert release.wait(10)

    fake = install(monkeypatch, fake=FakeClient(on_send=hold))
    verify_enable()
    approved = approve(telegram_proposal(inbox(), "Concurrent"))
    delivery = create_delivery(approved)

    async def race() -> tuple[httpx.Response, httpx.Response]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1/api/v1/"
        ) as client:
            first = asyncio.create_task(
                client.post(
                    f"deliveries/{delivery['id']}/attempt",
                    json={"idempotency_key": "one"},
                )
            )
            await asyncio.to_thread(started.wait, 5)
            second = await client.post(
                f"deliveries/{delivery['id']}/attempt",
                json={"idempotency_key": "two"},
            )
            release.set()
            return await first, second

    first, second = asyncio.run(race())
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    assert first.status_code == 200
    assert first.json()["status"] == "delivered"
    assert second.json()["code"] == "delivery_in_progress"
    assert len(fake.sends) == 1
    assert attempt(delivery)["status"] == "delivered"
    assert len(fake.sends) == 1


def test_rate_limit_retry_after_and_connect_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(
        monkeypatch,
        fake=FakeClient(
            send_results=[
                SendResult(
                    "retryable",
                    error_code="rate_limited",
                    http_status=429,
                    retry_after=60,
                ),
                SendResult("delivered", message_id=88, http_status=200),
                SendResult("retryable", error_code="connection_failed"),
                SendResult("delivered", message_id=89, http_status=200),
            ]
        ),
    )
    verify_enable()
    limited = create_delivery(approve(telegram_proposal(inbox(), "Rate limited")))
    first = attempt(limited)
    assert first["status"] == "retryable"
    assert first["retry_after"] == 60 and first["http_status"] == 429
    assert first["next_attempt_at"]
    early = request(f"deliveries/{limited['id']}/attempt", {"idempotency_key": "early"}, 409)
    assert early.json()["code"] == "retry_not_due"
    assert len(fake.sends) == 1
    with database().begin() as conn:
        conn.execute(
            text(
                """UPDATE external_deliveries SET next_attempt_at=clock_timestamp()
                   WHERE delivery_id=:id"""
            ),
            {"id": UUID(limited["id"])},
        )
    delivered = attempt(limited)
    assert delivered["status"] == "delivered"
    assert delivered["parts"][0]["provider_message_id"] == 88
    assert len(fake.sends) == 2
    offline = create_delivery(approve(telegram_proposal(inbox(), "Connect failure")))
    retry = attempt(offline)
    assert retry["status"] == "retryable" and retry["error_code"] == "connection_failed"
    assert retry["next_attempt_at"]
    assert attempt(offline)["status"] == "delivered"
    assert len(fake.sends) == 4


def test_permanent_failure_and_unknown_reconciliation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(
        monkeypatch,
        fake=FakeClient(
            send_results=[
                SendResult("permanent", error_code="bot_blocked", http_status=403),
                SendResult("unknown", error_code="request_timeout"),
                SendResult("unknown", error_code="telegram_server_error", http_status=500),
                SendResult("delivered", message_id=91, http_status=200),
            ]
        ),
    )
    verify_enable()
    permanent = create_delivery(approve(telegram_proposal(inbox(), "Blocked")))
    failed = attempt(permanent)
    assert failed["status"] == "permanent" and failed["error_code"] == "bot_blocked"
    assert failed["http_status"] == 403
    assert failed["parts"][0]["status"] == "permanent"
    assert attempt(permanent)["status"] == "permanent"
    assert len(fake.sends) == 1
    ambiguous = create_delivery(approve(telegram_proposal(inbox(), "Maybe sent")))
    unknown = attempt(ambiguous)
    assert unknown["status"] == "unknown" and unknown["error_code"] == "request_timeout"
    assert unknown["parts"][0]["status"] == "unknown"
    assert attempt(ambiguous)["status"] == "unknown"
    assert len(fake.sends) == 2
    reconciled = request(
        f"deliveries/{ambiguous['id']}/reconcile",
        {
            "outcome": "delivered",
            "part_index": 1,
            "uncertainty_id": unknown["parts"][0]["uncertainty_id"],
            "idempotency_key": "mark",
        },
    ).json()
    assert reconciled["status"] == "delivered" and reconciled["reconciled_at"]
    assert reconciled["parts"][0]["status"] == "delivered"
    assert attempt(ambiguous)["status"] == "delivered"
    assert len(fake.sends) == 2
    server = create_delivery(approve(telegram_proposal(inbox(), "Server error")))
    server_result = attempt(server)
    assert server_result["status"] == "unknown"
    assert server_result["error_code"] == "telegram_server_error"
    assert server_result["http_status"] == 500
    not_sent = request(
        f"deliveries/{server['id']}/reconcile",
        {
            "outcome": "not_delivered",
            "part_index": 1,
            "uncertainty_id": server_result["parts"][0]["uncertainty_id"],
            "idempotency_key": "not-sent",
        },
    ).json()
    assert not_sent["status"] == "ready" and not_sent["parts"][0]["status"] == "pending"
    sent_after = attempt(server)
    assert sent_after["status"] == "delivered"
    assert sent_after["parts"][0]["provider_message_id"] == 91
    assert len(fake.sends) == 4


def test_crash_recovery_marks_unknown_and_never_blindly_resends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch)
    verify_enable()
    delivery = create_delivery(approve(telegram_proposal(inbox(), "Interrupted")))
    token = uuid4()
    with database().begin() as conn:
        conn.execute(
            text("""UPDATE external_deliveries
                    SET status='sending', attempts=1, attempt_token=:token,
                        attempt_started_at=clock_timestamp(),
                        lease_until=clock_timestamp()-interval '1 second'
                    WHERE delivery_id=:id"""),
            {"id": UUID(delivery["id"]), "token": token},
        )
        conn.execute(
            text("""UPDATE external_delivery_parts
                    SET status='sending', attempts=1
                    WHERE delivery_id=:id"""),
            {"id": UUID(delivery["id"])},
        )
    assert deliveries.recover_stale(DEMO_SPACE) >= 1
    recovered = request(f"deliveries/{delivery['id']}").json()
    assert recovered["status"] == "unknown"
    assert recovered["error_code"] == "interrupted_outcome_unknown"
    assert recovered["parts"][0]["status"] == "unknown"
    assert attempt(recovered)["status"] == "unknown"
    assert fake.sends == []
    ready = request(
        f"deliveries/{delivery['id']}/reconcile",
        {
            "outcome": "not_delivered",
            "part_index": 1,
            "uncertainty_id": recovered["parts"][0]["uncertainty_id"],
            "idempotency_key": "reconcile",
        },
    ).json()
    assert ready["status"] == "ready"
    finished = attempt(ready)
    assert finished["status"] == "delivered"
    assert len(fake.sends) == 1


def test_oversized_unicode_parts_and_partial_resume(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message = "Проверка 😀 и кириллица\n" * 250
    parts = telegram.split_message(message)
    assert len(parts) >= 2 and "".join(parts) == message
    fake = install(
        monkeypatch,
        fake=FakeClient(
            send_results=[
                SendResult("delivered", message_id=701, http_status=200),
                SendResult(
                    "retryable",
                    error_code="rate_limited",
                    http_status=429,
                    retry_after=1,
                ),
                SendResult("delivered", message_id=702, http_status=200),
            ]
        ),
    )
    verify_enable()
    delivery = create_delivery(approve(telegram_proposal(inbox(), message)))
    assert len(delivery["parts"]) == len(parts)
    assert [part["text"] for part in delivery["parts"]] == parts
    partial = attempt(delivery)
    assert partial["status"] == "retryable"
    assert partial["parts"][0]["status"] == "delivered"
    assert partial["parts"][0]["provider_message_id"] == 701
    assert partial["parts"][1]["status"] == "pending"
    assert len(fake.sends) == 2
    with database().begin() as conn:
        conn.execute(
            text(
                """UPDATE external_deliveries SET next_attempt_at=clock_timestamp()
                   WHERE delivery_id=:id"""
            ),
            {"id": UUID(delivery["id"])},
        )
    finished = attempt(partial)
    assert finished["status"] == "delivered"
    assert [part["status"] for part in finished["parts"]] == ["delivered"] * len(parts)
    assert finished["parts"][0]["provider_message_id"] == 701
    assert finished["parts"][1]["provider_message_id"] == 702
    assert len(fake.sends) == 3
    assert fake.sends[0][1] == parts[0]
    assert fake.sends[1][1] == parts[1] == fake.sends[2][1]
    assert attempt(finished)["status"] == "delivered"
    assert len(fake.sends) == 3


def test_webhook_secret_validation_dedup_commands_and_polling_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch)
    assert fake.sends == []
    verified = request("integrations/telegram/verify", {"idempotency_key": "verify-webhook"})
    assert verified.json()["status"] == "disabled"
    status = request("integrations/telegram/status").json()
    assert status["webhook_secret_configured"] is True
    headers = {"X-Telegram-Bot-Api-Secret-Token": SECRET}
    update = {
        "update_id": 100,
        "message": {"chat": {"id": int(CHAT)}, "text": "/start@nexusgithub_bot"},
    }

    def post(
        body: Document | None = None,
        *,
        headers: dict[str, str] | None = None,
        content: bytes | None = None,
    ) -> httpx.Response:
        async def send() -> httpx.Response:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
                path = "/api/v1/integrations/telegram/webhook"
                if content is not None:
                    return await c.post(path, headers=headers, content=content)
                return await c.post(path, headers=headers, json=body)

        return asyncio.run(send())

    first = post(update, headers=headers)
    assert first.status_code == 200 and first.json()["duplicate"] is False
    current = request("integrations/telegram/status").json()
    assert current["status"] == "disabled" and current["destination"] is None
    with database().connect() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM integration_connections WHERE status='disabled'")
            )
            == 1
        )
    assert post(update, headers=headers).json()["duplicate"] is True
    assert (
        post(
            {"update_id": 101, "message": {"chat": {"id": 999}, "text": "/start"}},
            headers=headers,
        ).status_code
        == 200
    )
    assert (
        post(
            {"update_id": 102, "message": {"chat": {"id": int(CHAT)}, "text": "/send"}},
            headers=headers,
        ).status_code
        == 200
    )
    assert (
        post({"update_id": 103, "callback_query": {"id": "1"}}, headers=headers).status_code == 200
    )
    rows = request("integrations/telegram/updates").json()
    by_id = {row["update_id"]: row for row in rows}
    assert by_id[100]["status"] == "accepted" and by_id[100]["command"] == "/start"
    assert by_id[101]["status"] == "unauthorized"
    assert by_id[102]["status"] == "rejected"
    assert by_id[103]["status"] == "unsupported"
    assert TOKEN not in json.dumps(rows)
    assert post(update, headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"}).status_code == 401
    assert post(update).status_code == 401
    assert post(update, headers=headers, content=b"not json").status_code == 400
    assert post({"message": {}}, headers=headers).status_code == 400
    huge = b'{"padding":"' + b"x" * 70000 + b'"}'
    assert post(update, headers=headers, content=huge).status_code == 413
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "")
    assert post(update, headers=headers).status_code == 503

    conflict_fake = FakeClient(
        webhook=WebhookResult(True, has_webhook=True),
        updates=[{"update_id": 200, "message": {"chat": {"id": int(CHAT)}, "text": "/start"}}],
    )
    install(monkeypatch, fake=conflict_fake, polling="1")
    with pytest.raises(telegram.PollingConflict):
        telegram.poll_once(DEMO_SPACE)
    assert conflict_fake.offsets == []
    conflict_fake.webhook = WebhookResult(True, has_webhook=False)
    assert telegram.poll_once(DEMO_SPACE) == 1
    assert conflict_fake.offsets == [None]
    assert telegram.poll_once(DEMO_SPACE) == 1
    assert conflict_fake.offsets[-1] == 201


def test_connection_disable_preserves_history_and_generation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch)
    verify_enable()
    root = inbox()
    approved = approve(telegram_proposal(root, "Before disable"))
    delivery = create_delivery(approved)
    assert attempt(delivery)["status"] == "delivered"
    disabled = request("integrations/telegram/disable", {"idempotency_key": "disable"}).json()
    assert disabled["status"] == "disabled"
    assert request(f"deliveries/{delivery['id']}").json()["status"] == "delivered"
    assert request(f"{root}").status_code == 200
    assert request(f"{root}/deliveries").json()[0]["status"] == "delivered"
    assert attempt(delivery)["status"] == "delivered"
    assert len(fake.sends) == 1
    assert request(f"{root}/approvals").json()[0]["status"] == "expired"
    enabled = request("integrations/telegram/enable", {"idempotency_key": "enable"}).json()
    assert enabled["generation"] > disabled["generation"]
    replacement = approve(telegram_proposal(root, "After re-enable", previous_id=approved["id"]))
    second = create_delivery(replacement)
    assert attempt(second)["status"] == "delivered"
    assert len(fake.sends) == 2


def test_source_revocation_and_access_checks_block_delivery(
    files: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert files
    fake = install(monkeypatch)
    verify_enable()
    notes = connect("notes", "note")
    calendar = connect("calendar", "events")
    run = daily(sources=(notes, calendar))
    assert command(run, "execute") in {"partial", "succeeded"}
    root = item(run)
    delivery = create_delivery(approve(telegram_proposal(root, "Private synthetic")))
    with monkeypatch.context() as patch:
        patch.setenv("NEXUS_SOURCE_FILES", "{}")
        blocked = request(
            f"deliveries/{delivery['id']}/attempt", {"idempotency_key": "blocked"}, 403
        )
        assert blocked.json()["code"] == "source_denied"
        assert fake.sends == []
    request(f"sources/{notes}/revoke", {"idempotency_key": "revoke"})
    request(f"deliveries/{delivery['id']}", status=404)
    request(f"deliveries/{delivery['id']}/attempt", {"idempotency_key": "gone"}, 404)
    assert fake.sends == []


def test_template_export_has_no_credentials_and_import_needs_local_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch)
    state = verify_enable()
    graph = json.loads(Path("examples/daily.json").read_text(encoding="utf-8"))
    draft = request(
        "workflows", {"idempotency_key": uuid4().hex, "name": "Portable", "graph": graph}, 201
    ).json()
    version = request(
        f"workflows/{draft['id']}/publish",
        {"idempotency_key": "publish", "expected_revision": 1},
        201,
    ).json()
    exported = request(f"versions/{version['id']}/template")
    template = exported.json()
    for secret in (TOKEN, CHAT, SECRET, state["connection_id"], "telegram"):
        assert secret not in exported.text
    assert fake.sends == []

    with database().begin() as conn:
        recipient = Store(conn, uuid4())
        recipient_id = recipient.workspace
        conn.execute(
            text("INSERT INTO simulation_grants(workspace_id) VALUES (:space)"),
            {"space": recipient_id},
        )
        new_draft = install_template(
            recipient,
            InstallTemplate(
                name="Imported",
                template=template,
                bindings={},
                idempotency_key=uuid4().hex,
            ),
        )
        published = recipient.publish(
            UUID(new_draft["id"]),
            Publish(expected_revision=1, idempotency_key="publish"),
            catalog(),
        )
        receipt = recipient.start(
            published["id"],
            StartRun.model_validate(
                {
                    "idempotency_key": uuid4().hex,
                    "mode": "local",
                    "input_refs": [{"dataset": "synthetic-2026-W02-v1", "day": "2026-01-06"}],
                }
            ),
        )
        job = Execution(recipient, receipt["run_id"])
        for _ in range(len(graph["nodes"])):
            job.advance(catalog())
        assert job.state()["status"] in {"succeeded", "partial"}
        inbox_node = next(
            node["id"] for node in new_draft["graph"]["nodes"] if node["type"] == "inbox"
        )
        with pytest.raises(StorageError) as error:
            approvals.create(
                recipient,
                receipt["run_id"],
                inbox_node,
                approvals.Proposal.model_validate(
                    {
                        "idempotency_key": uuid4().hex,
                        "recipient": f"telegram:{CHAT}",
                        "text": "Imported workflow",
                        "provider": "telegram",
                        "destination": CHAT,
                    }
                ),
            )
        assert error.value.code == "connection_unavailable"
    with database().connect() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM integration_connections WHERE workspace_id=:space"),
                {"space": recipient_id},
            )
            == 0
        )
    assert fake.sends == []


def test_secret_redaction_across_database_records(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install(monkeypatch)
    verify_enable()
    root = inbox()
    approved = approve(telegram_proposal(root, "Secret scan"))
    delivery = create_delivery(approved)
    delivered = attempt(delivery)
    assert delivered["status"] == "delivered"
    with database().connect() as conn:
        dump = conn.execute(
            text("""SELECT
                (SELECT coalesce(json_agg(c), '[]')::text FROM integration_connections c) ||
                (SELECT coalesce(json_agg(d), '[]')::text FROM external_deliveries d) ||
                (SELECT coalesce(json_agg(p), '[]')::text FROM external_delivery_parts p) ||
                (SELECT coalesce(json_agg(e), '[]')::text FROM external_delivery_events e) ||
                (SELECT coalesce(json_agg(m), '[]')::text FROM commands m) ||
                (SELECT coalesce(json_agg(a), '[]')::text FROM approvals a) ||
                (SELECT coalesce(json_agg(u), '[]')::text FROM telegram_updates u)""")
        ).scalar_one()
    assert TOKEN not in dump and SECRET not in dump
    with database().connect() as conn:
        receipt = conn.scalar(
            text("SELECT response::text FROM commands WHERE operation=:op"),
            {"op": f"delivery:{approved['id']}"},
        )
    assert receipt is not None and "Secret scan" not in receipt and TOKEN not in receipt
    assert fake.sends == [(CHAT, "Secret scan")]


def test_telegram_history_blocks_downgrade(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch)
    verify_enable()
    approved = approve(telegram_proposal(inbox(), "Downgrade guard"))
    create_delivery(approved)
    script = ScriptDirectory.from_config(Config("alembic.ini")).get_revision("0013")
    assert script is not None
    with database().connect() as conn, Operations.context(MigrationContext.configure(conn)):
        with pytest.raises(DBAPIError, match="Cannot remove Telegram delivery history"):
            script.module.downgrade()
        conn.rollback()
