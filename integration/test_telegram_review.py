import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path
from threading import Event, Thread
from typing import Any, cast
from uuid import UUID, uuid4

import httpx
import pytest
from alembic import command as alembic_command
from alembic.config import Config
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError

from nexus import deliveries, telegram
from nexus.api import app
from nexus.database import DEMO_SPACE, SCHEMA, database
from nexus.revisions import Command, Document
from nexus.storage import Store
from nexus.telegram import MeResult, SendResult, WebhookResult

from .test_daily import daily, item
from .test_execution import command, request
from .test_sources import connect
from .test_telegram import (
    CHAT,
    SECRET,
    FakeClient,
    approve,
    attempt,
    clear_telegram,
    create_delivery,
    inbox,
    install,
    telegram_proposal,
    verify_enable,
)


@pytest.fixture(autouse=True)
def clean_tables() -> object:
    clear_telegram()
    yield
    clear_telegram()


def _run_reconcile(
    delivery: Document,
    *,
    outcome: str = "delivered",
    part_index: int = 1,
    uncertainty_id: str,
    key: str,
    status: int = 200,
    provider_message_id: int | None = None,
) -> httpx.Response:
    body: Document = {
        "idempotency_key": key,
        "outcome": outcome,
        "part_index": part_index,
        "uncertainty_id": uncertainty_id,
    }
    if provider_message_id is not None:
        body["provider_message_id"] = provider_message_id
    return request(f"deliveries/{delivery['id']}/reconcile", body, status)


def test_reconcile_authorizes_run_and_denial_preserves_state(
    files: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert files
    fake = install(
        monkeypatch,
        fake=FakeClient(send_results=[SendResult("unknown", error_code="request_timeout")]),
    )
    verify_enable()
    notes, calendar = connect("notes", "note"), connect("calendar", "events")
    run = daily(sources=(notes, calendar))
    assert command(run, "execute") in {"partial", "succeeded"}
    root = item(run)
    delivery = create_delivery(approve(telegram_proposal(root, "Synthetic protected text")))
    unknown = attempt(delivery, key="unknown")
    part = unknown["parts"][0]
    assert unknown["status"] == "unknown" and part["uncertainty_id"]
    before = request(f"deliveries/{delivery['id']}").json()
    with monkeypatch.context() as patch:
        patch.setenv("NEXUS_SOURCE_FILES", "{}")
        request(f"deliveries/{delivery['id']}", status=403)
        denied = _run_reconcile(
            delivery,
            uncertainty_id=part["uncertainty_id"],
            key="denied-reconcile",
            status=403,
        )
        assert denied.json()["code"] == "source_denied"
        assert "Synthetic protected text" not in denied.text
    after = request(f"deliveries/{delivery['id']}").json()
    assert after["status"] == before["status"]
    assert after["parts"] == before["parts"]
    assert after["events"] == before["events"]
    assert fake.sends == [fake.sends[0]]
    with database().connect() as conn:
        receipt = conn.scalar(
            text("""SELECT count(*) FROM commands
                    WHERE workspace_id=:space AND operation=:op AND command_key=:key"""),
            {
                "space": UUID("bce876df-11ed-41c4-baff-a7a34e679846"),
                "op": f"delivery-reconcile:{delivery['id']}",
                "key": "denied-reconcile",
            },
        )
    assert receipt == 0


def test_reconcile_receipts_bind_part_and_uncertainty(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install(
        monkeypatch,
        fake=FakeClient(
            send_results=[
                SendResult("unknown", error_code="request_timeout"),
                SendResult("unknown", error_code="telegram_server_error", http_status=500),
                SendResult("delivered", message_id=901, http_status=200),
            ]
        ),
    )
    verify_enable()
    delivery = create_delivery(approve(telegram_proposal(inbox(), "First uncertain message")))
    first = attempt(delivery, key="attempt-a")
    first_part = first["parts"][0]
    assert first_part["status"] == "unknown" and first_part["uncertainty_id"]
    resolved = _run_reconcile(
        first,
        outcome="not_delivered",
        uncertainty_id=first_part["uncertainty_id"],
        key="reconcile-r",
    ).json()
    assert resolved["status"] == "ready" and resolved["parts"][0]["uncertainty_id"] is None
    second = attempt(first, key="attempt-b")
    second_part = second["parts"][0]
    assert second["status"] == "unknown" and second["parts"][0]["uncertainty_id"]
    assert second_part["uncertainty_id"] != first_part["uncertainty_id"]
    assert len(fake.sends) == 2

    replay_r = _run_reconcile(
        first,
        outcome="not_delivered",
        uncertainty_id=first_part["uncertainty_id"],
        key="reconcile-r",
    )
    assert replay_r.status_code == 200
    current = request(f"deliveries/{first['id']}").json()
    assert current["status"] == "unknown"
    assert current["parts"][0]["uncertainty_id"] == second_part["uncertainty_id"]
    replay_b = attempt(first, key="attempt-b")
    assert replay_b["status"] == "unknown"
    assert len(fake.sends) == 2

    stale = _run_reconcile(
        first,
        outcome="delivered",
        uncertainty_id=first_part["uncertainty_id"],
        key="fresh-tab-stale",
        status=409,
    )
    assert stale.json()["code"] == "stale_uncertainty"
    wrong_part = _run_reconcile(
        first,
        outcome="delivered",
        part_index=2,
        uncertainty_id=second_part["uncertainty_id"],
        key="wrong-part",
        status=409,
    )
    assert wrong_part.json()["code"] == "stale_uncertainty"
    unchanged = request(f"deliveries/{first['id']}").json()
    assert unchanged["status"] == "unknown"
    assert len(fake.sends) == 2

    final = _run_reconcile(
        first,
        outcome="delivered",
        uncertainty_id=second_part["uncertainty_id"],
        key="fresh-correct",
    ).json()
    assert final["status"] == "delivered"
    assert final["parts"][0]["uncertainty_id"] is None
    assert len(fake.sends) == 2


def test_multipart_uncertainty_is_part_scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    message = "Часть сообщения 😀\n" * 250
    assert len(telegram.split_message(message)) >= 2
    fake = install(
        monkeypatch,
        fake=FakeClient(
            send_results=[
                SendResult("delivered", message_id=910, http_status=200),
                SendResult("unknown", error_code="request_timeout"),
            ]
        ),
    )
    verify_enable()
    delivery = create_delivery(approve(telegram_proposal(inbox(), message)))
    unknown = attempt(delivery, key="multi-attempt")
    assert unknown["status"] == "unknown"
    assert unknown["parts"][0]["status"] == "delivered"
    assert unknown["parts"][1]["status"] == "unknown"
    token = unknown["parts"][1]["uncertainty_id"]
    assert token
    wrong = _run_reconcile(
        delivery,
        outcome="delivered",
        part_index=1,
        uncertainty_id=token,
        key="wrong-index",
        status=409,
    )
    assert wrong.json()["code"] == "stale_uncertainty"
    reconciled = _run_reconcile(
        delivery,
        outcome="delivered",
        part_index=2,
        uncertainty_id=token,
        key="right-index",
    ).json()
    assert reconciled["status"] == "delivered"
    assert reconciled["parts"][0]["provider_message_id"] == 910
    assert len(fake.sends) == 2


def test_bot_change_fails_closed_and_requires_fresh_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot_a = FakeClient(me=MeResult(True, 111, "bot_a"))
    install(monkeypatch, fake=bot_a)
    verify_enable()
    root = inbox()
    approved = approve(telegram_proposal(root, "Bound to bot A"))
    delivery = create_delivery(approved)
    bot_b = FakeClient(me=MeResult(True, 222, "bot_b"))
    install(
        monkeypatch,
        fake=bot_b,
        token="222222222:" + "B" * 35,
    )
    blocked = attempt(delivery, key="through-b")
    assert bot_a.sends == [] and bot_b.sends == []
    assert blocked["status"] == "cancelled"
    assert blocked["error_code"] == "bot_identity_mismatch"
    status = request("integrations/telegram/status").json()
    assert status["status"] == "unverified" and status["destination"] is None
    early_enable = request("integrations/telegram/enable", {"idempotency_key": "early"}, 409)
    assert early_enable.json()["code"] == "verification_required"
    assert request(f"{root}/approvals").json()[0]["status"] == "expired"
    verified = request("integrations/telegram/verify", {"idempotency_key": uuid4().hex}).json()
    assert verified["status"] == "disabled" and verified["bot"]["username"] == "bot_b"
    enabled = request("integrations/telegram/enable", {"idempotency_key": uuid4().hex}).json()
    assert enabled["status"] == "enabled"
    fresh = approve(telegram_proposal(root, "Fresh approval for bot B", previous_id=approved["id"]))
    fresh_delivery = create_delivery(fresh)
    delivered = attempt(fresh_delivery, key="fresh-b")
    assert delivered["status"] == "delivered"
    assert len(bot_b.sends) == 1 and bot_a.sends == []


def test_restart_same_db_and_chat_keeps_working_with_same_bot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot_a = FakeClient(me=MeResult(True, 111, "bot_a"))
    install(monkeypatch, fake=bot_a)
    verify_enable()
    delivery = create_delivery(approve(telegram_proposal(inbox(), "After restart")))
    database().dispose()
    restarted = FakeClient(me=MeResult(True, 111, "bot_a"))
    monkeypatch.setattr(telegram, "transport", lambda settings: restarted)
    delivered = attempt(delivery, key="restart-attempt")
    assert delivered["status"] == "delivered"
    assert len(restarted.sends) == 1 and bot_a.sends == []


def test_revoke_during_client_preparation_prevents_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot_a = FakeClient(me=MeResult(True, 111, "bot_a"))
    install(monkeypatch, fake=bot_a)
    verify_enable()
    delivery = create_delivery(approve(telegram_proposal(inbox(), "Paused before dispatch")))
    entered, gate = Event(), Event()
    prepared = FakeClient(me=MeResult(True, 111, "bot_a"))

    def paused_transport(settings: object) -> FakeClient:
        entered.set()
        assert gate.wait(10)
        return prepared

    monkeypatch.setattr(telegram, "transport", paused_transport)
    holder: dict[str, object] = {}

    def worker() -> None:
        try:
            holder["result"] = deliveries.attempt(
                DEMO_SPACE,
                UUID(delivery["id"]),
                Command(idempotency_key="paused-attempt"),
            )
        except BaseException as error:
            holder["error"] = error

    thread = Thread(target=worker, daemon=True)
    thread.start()
    assert entered.wait(10)
    revoked = request("integrations/telegram/revoke", {"idempotency_key": "revoke-paused"})
    assert revoked.json()["status"] == "revoked"
    gate.set()
    thread.join(10)
    assert not thread.is_alive()
    if "error" in holder:
        raise holder["error"]  # type: ignore[misc]
    result = holder["result"]
    assert isinstance(result, dict) and result["status"] == "cancelled"
    assert prepared.sends == [] and bot_a.sends == []


def test_paused_worker_lease_expiry_is_fenced_before_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot_a = FakeClient(me=MeResult(True, 111, "bot_a"))
    install(monkeypatch, fake=bot_a)
    verify_enable()
    delivery = create_delivery(approve(telegram_proposal(inbox(), "Expiring lease")))
    real_fence = deliveries._fence
    entered, gate = Event(), Event()

    def paused_fence(
        workspace: UUID,
        delivery_id: UUID,
        token: UUID,
        part_index: int,
        settings: telegram.Config,
        runtime_bot: tuple[int, str] | None,
    ) -> Document:
        entered.set()
        assert gate.wait(10)
        return real_fence(workspace, delivery_id, token, part_index, settings, runtime_bot)

    monkeypatch.setattr(deliveries, "_fence", paused_fence)
    holder: dict[str, object] = {}

    def worker() -> None:
        try:
            holder["result"] = deliveries.attempt(
                DEMO_SPACE,
                UUID(delivery["id"]),
                Command(idempotency_key="lease-attempt"),
            )
        except BaseException as error:
            holder["error"] = error

    thread = Thread(target=worker, daemon=True)
    thread.start()
    assert entered.wait(10)
    with database().begin() as conn:
        conn.execute(
            text("""UPDATE external_deliveries
                    SET lease_until=clock_timestamp()-interval '1 second'
                    WHERE delivery_id=:id"""),
            {"id": UUID(delivery["id"])},
        )
    assert deliveries.recover_stale(DEMO_SPACE) == 0
    gate.set()
    thread.join(10)
    assert not thread.is_alive()
    if "error" in holder:
        raise holder["error"]  # type: ignore[misc]
    assert bot_a.sends == []
    current = request(f"deliveries/{delivery['id']}").json()
    assert current["status"] == "unknown"
    assert current["error_code"] == "interrupted_outcome_unknown"
    assert current["parts"][0]["status"] == "unknown"
    assert current["parts"][0]["uncertainty_id"]


def test_revoke_verify_enable_requires_fresh_approval_and_sends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch)
    verify_enable()
    root = inbox()
    approved = approve(telegram_proposal(root, "Before revoke"))
    assert attempt(create_delivery(approved))["status"] == "delivered"
    request("integrations/telegram/revoke", {"idempotency_key": "revoke"})
    verified = request("integrations/telegram/verify", {"idempotency_key": "verify-again"}).json()
    assert verified["status"] == "disabled" and verified["destination"] is None
    enabled = request("integrations/telegram/enable", {"idempotency_key": "enable-again"}).json()
    assert enabled["status"] == "enabled" and enabled["destination"]["chat_id"] == CHAT
    old_delivery = create_delivery(approved)
    assert old_delivery["status"] == "delivered" and len(fake.sends) == 1
    fresh = approve(telegram_proposal(root, "Fresh after rebind", previous_id=approved["id"]))
    result = attempt(create_delivery(fresh), key="fresh-after-rebind")
    assert result["status"] == "delivered"
    assert len(fake.sends) == 2


def test_webhook_isolated_from_polling_cursor_and_one_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeClient(me=MeResult(True, 111, "bot_a"))
    install(monkeypatch, fake=fake, polling="0")
    verify_enable()
    headers = {"X-Telegram-Bot-Api-Secret-Token": SECRET}

    def update(update_id: int) -> Document:
        return {
            "update_id": update_id,
            "message": {"chat": {"id": int(CHAT)}, "text": "/start"},
        }

    def post(body: Document, *, provided: dict[str, str] | None = headers) -> httpx.Response:
        async def send() -> httpx.Response:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
                return await c.post(
                    "/api/v1/integrations/telegram/webhook", headers=provided, json=body
                )

        return asyncio.run(send())

    assert post(update(200)).status_code == 200
    assert post(update(150)).status_code == 200
    with database().connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM telegram_poll_state")) == 0
    monkeypatch.setenv("TELEGRAM_POLLING_ENABLED", "1")
    assert post(update(210)).status_code == 409
    fake.webhook = WebhookResult(True, has_webhook=False)
    fake.updates = [update(140), update(150), update(160)]
    assert telegram.poll_once(DEMO_SPACE) == 3
    assert fake.offsets == [None]
    with database().connect() as conn:
        ids = conn.scalars(
            text("SELECT update_id FROM telegram_updates WHERE bot_id=111 ORDER BY update_id")
        ).all()
        assert ids == [140, 150, 160, 200]
        assert (
            conn.scalar(text("SELECT last_update_id FROM telegram_poll_state WHERE bot_id=111"))
            == 160
        )
    monkeypatch.setenv("TELEGRAM_POLLING_ENABLED", "0")
    assert post(update(170)).status_code == 200
    with database().connect() as conn:
        assert (
            conn.scalar(text("SELECT last_update_id FROM telegram_poll_state WHERE bot_id=111"))
            == 160
        )
    monkeypatch.setenv("TELEGRAM_POLLING_ENABLED", "1")
    fake.updates = [update(155), update(170), update(180)]
    assert telegram.poll_once(DEMO_SPACE) == 3
    assert fake.offsets[-1] == 161
    with database().connect() as conn:
        assert (
            conn.scalar(text("SELECT last_update_id FROM telegram_poll_state WHERE bot_id=111"))
            == 180
        )
        assert conn.scalar(text("SELECT count(*) FROM telegram_updates WHERE bot_id=111")) == 7


def test_polling_partitions_bots_and_resets_after_week(monkeypatch: pytest.MonkeyPatch) -> None:
    bot_a = FakeClient(me=MeResult(True, 111, "bot_a"), webhook=WebhookResult(True, False))
    install(monkeypatch, fake=bot_a, polling="1")
    verify_enable()

    def update(update_id: int) -> Document:
        return {
            "update_id": update_id,
            "message": {"chat": {"id": int(CHAT)}, "text": "/start"},
        }

    bot_a.updates = [update(500)]
    assert telegram.poll_once(DEMO_SPACE) == 1
    assert bot_a.offsets == [None]
    bot_b = FakeClient(me=MeResult(True, 222, "bot_b"), webhook=WebhookResult(True, False))
    install(
        monkeypatch,
        fake=bot_b,
        token="222222222:" + "B" * 35,
        polling="1",
    )
    verified = request("integrations/telegram/verify", {"idempotency_key": "verify-b"}).json()
    assert verified["status"] == "disabled"
    request("integrations/telegram/enable", {"idempotency_key": "enable-b"})
    bot_b.updates = [update(5)]
    assert telegram.poll_once(DEMO_SPACE) == 1
    assert bot_b.offsets == [None]
    with database().connect() as conn:
        rows = conn.execute(
            text("""SELECT bot_id, update_id FROM telegram_updates
                    WHERE bot_id IN (111,222) ORDER BY bot_id, update_id""")
        ).all()
        assert rows == [(111, 500), (222, 5)]
        assert (
            conn.scalar(text("SELECT last_update_id FROM telegram_poll_state WHERE bot_id=111"))
            == 500
        )
        assert (
            conn.scalar(text("SELECT last_update_id FROM telegram_poll_state WHERE bot_id=222"))
            == 5
        )
    with database().begin() as conn:
        conn.execute(
            text("""UPDATE telegram_poll_state
                    SET last_update_id=9000, last_update_at=clock_timestamp()-interval '8 days'
                    WHERE bot_id=222""")
        )
    bot_b.updates = [update(42)]
    assert telegram.poll_once(DEMO_SPACE) == 1
    assert bot_b.offsets[-1] is None
    with database().connect() as conn:
        state = (
            conn.execute(
                text("""SELECT last_update_id,
                           last_update_at > clock_timestamp()-interval '1 day' AS fresh
                    FROM telegram_poll_state WHERE bot_id=222""")
            )
            .mappings()
            .one()
        )
        assert state["last_update_id"] == 42 and state["fresh"] is True
        assert (
            conn.scalar(
                text("SELECT count(*) FROM telegram_updates WHERE bot_id=222 AND update_id=42")
            )
            == 1
        )


def test_approval_channel_check_rejects_all_partial_nulls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install(monkeypatch)
    root = inbox()
    row = request(
        f"{root}/approvals",
        {
            "recipient": "owner@example.test",
            "text": "Check constraint",
            "idempotency_key": "constraint",
        },
    ).json()
    invalid = [
        (None, CHAT, None),
        (None, None, 1),
        (None, CHAT, 1),
        ("telegram", None, None),
        ("telegram", CHAT, None),
        ("telegram", None, 1),
        ("other", CHAT, 1),
    ]
    with database().connect() as conn:
        trans = conn.begin()
        try:
            for provider, destination, generation in invalid:
                with pytest.raises(DBAPIError):
                    with conn.begin_nested():
                        conn.execute(
                            text("""UPDATE approvals SET provider=:p,
                                    destination=:d, connection_generation=:g WHERE id=:id"""),
                            {
                                "p": provider,
                                "d": destination,
                                "g": generation,
                                "id": UUID(row["id"]),
                            },
                        )
            with conn.begin_nested():
                conn.execute(
                    text("""UPDATE approvals SET provider=NULL,
                            destination=NULL, connection_generation=NULL WHERE id=:id"""),
                    {"id": UUID(row["id"])},
                )
            with conn.begin_nested():
                conn.execute(
                    text("""UPDATE approvals SET provider='telegram',
                            destination=:d, connection_generation=1 WHERE id=:id"""),
                    {"d": CHAT, "id": UUID(row["id"])},
                )
        finally:
            trans.rollback()


def test_upgrade_from_0013_preserves_history(monkeypatch: pytest.MonkeyPatch) -> None:
    original = database()
    original_url = original.url
    admin = create_engine(
        original_url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
    )
    name = "nexus_n16_" + uuid4().hex[:12]
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    temp_url = original_url.set(database=name)
    old_env = os.environ.get("NEXUS_DATABASE_URL")
    try:
        monkeypatch.setenv("NEXUS_DATABASE_URL", temp_url.render_as_string(hide_password=False))
        database.cache_clear()
        cfg = Config("alembic.ini")
        alembic_command.upgrade(cfg, "0013")
        ws, wf, ver, run = uuid4(), uuid4(), uuid4(), uuid4()
        approval_id, delivery_id = uuid4(), uuid4()
        with database().begin() as conn:
            conn.execute(
                text("""INSERT INTO workflows(workspace_id,id,name,graph,layout)
                        VALUES (:ws,:id,'w','{}','{}')"""),
                {"ws": ws, "id": wf},
            )
            conn.execute(
                text("""INSERT INTO versions(workspace_id,id,workflow_id,number,
                           draft_revision,graph,layout,contracts,digest)
                        VALUES (:ws,:id,:wf,1,1,'{}','{}','{}','d')"""),
                {"ws": ws, "id": ver, "wf": wf},
            )
            conn.execute(
                text("""INSERT INTO run_inputs(workspace_id,run_id,workflow_version_id,
                           mode,input_refs,snapshot,digest)
                        VALUES (:ws,:run,:ver,'local','[]','{}','d')"""),
                {"ws": ws, "run": run, "ver": ver},
            )
            conn.execute(
                text("INSERT INTO runs(workspace_id,run_id,status) VALUES (:ws,:run,'succeeded')"),
                {"ws": ws, "run": run},
            )
            conn.execute(
                text("""INSERT INTO local_inbox(workspace_id,run_id,node_id,item_id,
                           brief,context)
                        VALUES (:ws,:run,'save','local/x/save','{}','{}')"""),
                {"ws": ws, "run": run},
            )
            conn.execute(
                text("""INSERT INTO integration_connections(workspace_id,provider,status,
                           generation,bot_id,bot_username,verified_at)
                        VALUES (:ws,'telegram','disabled',1,555,'bot555',clock_timestamp())"""),
                {"ws": ws},
            )
            conn.execute(
                text("""INSERT INTO telegram_updates(workspace_id,update_id,kind,status,command)
                        VALUES (:ws,42,'message','accepted','/start')"""),
                {"ws": ws},
            )
            conn.execute(
                text("""INSERT INTO telegram_poll_state(workspace_id,last_update_id)
                        VALUES (:ws,42)"""),
                {"ws": ws},
            )
            conn.execute(
                text("""INSERT INTO approvals(workspace_id,id,run_id,node_id,version_id,
                           grant_id,revision,recipient,message,payload_hash,status)
                        VALUES (:ws,:appr,:run,'save',:ver,gen_random_uuid(),1,
                                'owner@example.test','text','hash','approved')"""),
                {"ws": ws, "appr": approval_id, "run": run, "ver": ver},
            )
            conn.execute(
                text("""INSERT INTO external_deliveries(workspace_id,delivery_id,approval_id,
                           run_id,node_id,version_id,approval_revision,provider,
                           destination_chat_id,connection_generation,payload_hash,content_hash,
                           status,error_code)
                        VALUES (:ws,:deliv,:appr,:run,'save',:ver,1,'telegram',:chat,1,
                                'hash','content','unknown','request_timeout')"""),
                {
                    "ws": ws,
                    "deliv": delivery_id,
                    "appr": approval_id,
                    "run": run,
                    "ver": ver,
                    "chat": CHAT,
                },
            )
            conn.execute(
                text("""INSERT INTO external_delivery_parts(workspace_id,delivery_id,
                           part_index,text,status)
                        VALUES (:ws,:deliv,1,'old text','unknown')"""),
                {"ws": ws, "deliv": delivery_id},
            )
        alembic_command.upgrade(cfg, "head")
        assert SCHEMA == "0015"
        with database().connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0015"
            assert conn.scalar(text("SELECT count(*) FROM telegram_updates")) == 0
            assert conn.scalar(text("SELECT count(*) FROM telegram_poll_state")) == 0
            legacy = [
                dict(row)
                for row in conn.execute(
                    text("""SELECT legacy_bot_id, update_id, status
                        FROM telegram_updates_legacy""")
                )
                .mappings()
                .all()
            ]
            assert legacy == [{"legacy_bot_id": None, "update_id": 42, "status": "accepted"}]
            legacy_state = (
                conn.execute(
                    text("""SELECT legacy_bot_id, last_update_id, last_update_at
                        FROM telegram_poll_state_legacy""")
                )
                .mappings()
                .one()
            )
            assert legacy_state["legacy_bot_id"] is None
            assert legacy_state["last_update_id"] == 42
            assert legacy_state["last_update_at"] is not None
            part = (
                conn.execute(text("SELECT text,status,uncertainty_id FROM external_delivery_parts"))
                .mappings()
                .one()
            )
            assert part["text"] == "old text" and part["status"] == "unknown"
            assert part["uncertainty_id"] is not None
            approval = (
                conn.execute(
                    text("SELECT recipient,provider FROM approvals WHERE id=:id"),
                    {"id": approval_id},
                )
                .mappings()
                .one()
            )
            assert approval == {"recipient": "owner@example.test", "provider": None}
        with pytest.raises(DBAPIError):
            with database().begin() as conn:
                conn.execute(
                    text("""UPDATE approvals SET destination=:d
                            WHERE id=:id"""),
                    {"d": CHAT, "id": approval_id},
                )
    finally:
        database.cache_clear()
        if old_env is None:
            os.environ.pop("NEXUS_DATABASE_URL", None)
        else:
            os.environ["NEXUS_DATABASE_URL"] = old_env
        database.cache_clear()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def _fence_pause(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Event, Event, dict[str, object]]:
    real_fence = deliveries._fence
    entered, gate = Event(), Event()
    holder: dict[str, object] = {"paused": False}

    def paused_fence(
        workspace: UUID,
        delivery_id: UUID,
        token: UUID,
        part_index: int,
        settings: telegram.Config,
        runtime_bot: tuple[int, str] | None,
    ) -> Document:
        result = real_fence(workspace, delivery_id, token, part_index, settings, runtime_bot)
        if result.get("action") == "send" and not holder["paused"]:
            holder["paused"] = True
            entered.set()
            assert gate.wait(10)
        return result

    monkeypatch.setattr(deliveries, "_fence", paused_fence)
    return entered, gate, holder


def test_post_fence_dispatch_is_visible_to_revoke_and_new_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch, fake=FakeClient(me=MeResult(True, 111, "bot_a")))
    verify_enable()
    root = inbox()
    approved = approve(telegram_proposal(root, "Post-fence dispatch"))
    delivery = create_delivery(approved)
    entered, gate, _ = _fence_pause(monkeypatch)
    worker_result: dict[str, object] = {}

    def worker() -> None:
        try:
            worker_result["value"] = deliveries.attempt(
                DEMO_SPACE,
                UUID(delivery["id"]),
                Command(idempotency_key="post-fence-one"),
            )
        except BaseException as error:
            worker_result["error"] = error

    thread = Thread(target=worker, daemon=True)
    thread.start()
    assert entered.wait(10)
    assert fake.sends == []
    in_flight = request(f"deliveries/{delivery['id']}").json()
    assert in_flight["status"] == "sending"
    revoked = request("integrations/telegram/revoke", {"idempotency_key": "race-revoke"}, 409)
    assert revoked.json()["code"] == "delivery_in_progress"
    disable = request("integrations/telegram/disable", {"idempotency_key": "race-disable"}, 409)
    assert disable.json()["code"] == "delivery_in_progress"
    supersede = request(
        f"{root}/approvals",
        {
            "idempotency_key": "race-supersede",
            "recipient": f"telegram:{CHAT}",
            "text": "Changed while dispatching",
            "provider": "telegram",
            "destination": CHAT,
            "previous_id": approved["id"],
        },
        409,
    )
    assert supersede.json()["code"] == "delivery_in_progress"
    competing = request(
        f"deliveries/{delivery['id']}/attempt", {"idempotency_key": "race-second"}, 409
    )
    assert competing.json()["code"] == "delivery_in_progress"
    assert request("integrations/telegram/status").json()["status"] == "enabled"
    assert fake.sends == []
    gate.set()
    thread.join(10)
    assert not thread.is_alive()
    if "error" in worker_result:
        raise worker_result["error"]  # type: ignore[misc]
    result = worker_result["value"]
    assert isinstance(result, dict) and result["status"] == "delivered"
    assert len(fake.sends) == 1
    revoked_after = request(
        "integrations/telegram/revoke", {"idempotency_key": "race-revoke-after"}
    ).json()
    assert revoked_after["status"] == "revoked"
    assert attempt(delivery, key="after-revoke")["status"] == "delivered"
    assert len(fake.sends) == 1


def test_post_fence_dispatch_blocks_expired_lease_recovery_reconcile_and_new_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch, fake=FakeClient(me=MeResult(True, 111, "bot_a")))
    verify_enable()
    approved = approve(telegram_proposal(inbox(), "Still in flight"))
    delivery = create_delivery(approved)
    entered, gate, _ = _fence_pause(monkeypatch)
    worker_result: dict[str, object] = {}

    def worker() -> None:
        try:
            worker_result["value"] = deliveries.attempt(
                DEMO_SPACE,
                UUID(delivery["id"]),
                Command(idempotency_key="post-fence-lease"),
            )
        except BaseException as error:
            worker_result["error"] = error

    thread = Thread(target=worker, daemon=True)
    thread.start()
    assert entered.wait(10)
    with database().begin() as conn:
        conn.execute(
            text("""UPDATE external_deliveries
                    SET lease_until=clock_timestamp()-interval '1 second'
                    WHERE delivery_id=:id"""),
            {"id": UUID(delivery["id"])},
        )
    assert deliveries.recover_stale(DEMO_SPACE) == 0
    rec = request(
        f"deliveries/{delivery['id']}/reconcile",
        {
            "idempotency_key": "race-reconcile",
            "outcome": "not_delivered",
            "part_index": 1,
            "uncertainty_id": str(uuid4()),
        },
        409,
    )
    assert rec.json()["code"] == "delivery_in_progress"
    new_attempt = request(
        f"deliveries/{delivery['id']}/attempt", {"idempotency_key": "race-new"}, 409
    )
    assert new_attempt.json()["code"] == "delivery_in_progress"
    assert fake.sends == []
    gate.set()
    thread.join(10)
    assert not thread.is_alive()
    if "error" in worker_result:
        raise worker_result["error"]  # type: ignore[misc]
    result = worker_result["value"]
    assert isinstance(result, dict) and result["status"] == "delivered"
    assert len(fake.sends) == 1
    assert fake.sends[0][1] == "Still in flight"


def test_lost_database_session_with_live_worker_preserves_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch, fake=FakeClient(me=MeResult(True, 111, "bot_a")))
    verify_enable()
    approved = approve(telegram_proposal(inbox(), "Lost DB session"))
    delivery = create_delivery(approved)
    held: list[object] = []

    def track(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        if "pg_try_advisory_lock(" in statement:
            held.append(conn)

    event.listen(database(), "after_cursor_execute", track)
    entered, gate, _ = _fence_pause(monkeypatch)
    worker_result: dict[str, object] = {}

    def worker() -> None:
        try:
            worker_result["value"] = deliveries.attempt(
                DEMO_SPACE,
                UUID(delivery["id"]),
                Command(idempotency_key="lost-session-worker"),
            )
        except BaseException as error:
            worker_result["error"] = error

    thread = Thread(target=worker, daemon=True)
    thread.start()
    try:
        assert entered.wait(10)
        assert len(held) == 1
        held_conn = cast(Any, held[0])
        held_conn.invalidate()
        with database().begin() as conn:
            conn.execute(
                text("""UPDATE external_deliveries
                        SET lease_until=clock_timestamp()-interval '61 seconds'
                        WHERE delivery_id=:id"""),
                {"id": UUID(delivery["id"])},
            )
        assert deliveries.recover_stale(DEMO_SPACE) == 0
        rec = request(
            f"deliveries/{delivery['id']}/reconcile",
            {
                "idempotency_key": "lost-session-reconcile",
                "outcome": "not_delivered",
                "part_index": 1,
                "uncertainty_id": str(uuid4()),
            },
            409,
        )
        assert rec.json()["code"] == "delivery_in_progress"
        new_attempt = request(
            f"deliveries/{delivery['id']}/attempt",
            {"idempotency_key": "lost-session-new"},
            409,
        )
        assert new_attempt.json()["code"] == "delivery_in_progress"
        revoke = request(
            "integrations/telegram/revoke",
            {"idempotency_key": "lost-session-revoke"},
            409,
        )
        assert revoke.json()["code"] == "delivery_in_progress"
        assert request(f"deliveries/{delivery['id']}").json()["status"] == "sending"
        assert fake.sends == []
    finally:
        gate.set()
        thread.join(10)
        event.remove(database(), "after_cursor_execute", track)
    assert not thread.is_alive()
    if "error" in worker_result:
        raise worker_result["error"]  # type: ignore[misc]
    result = worker_result["value"]
    assert isinstance(result, dict) and result["status"] == "delivered"
    assert len(fake.sends) == 1
    current = request(f"deliveries/{delivery['id']}").json()
    assert current["status"] == "delivered"
    assert current["parts"][0]["provider_message_id"] == 5001
    assert attempt(delivery, key="lost-session-after")["status"] == "delivered"
    assert len(fake.sends) == 1


def test_actual_process_death_releases_interprocess_dispatch_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch, fake=FakeClient(me=MeResult(True, 111, "bot_a")))
    verify_enable()
    approved = approve(telegram_proposal(inbox(), "Process death"))
    delivery = create_delivery(approved)
    token = uuid4()
    with database().begin() as conn:
        conn.execute(
            text("""UPDATE external_deliveries
                    SET status='sending', attempts=1, attempt_token=:token,
                        attempt_started_at=clock_timestamp(),
                        lease_until=clock_timestamp()-interval '61 seconds'
                    WHERE delivery_id=:id"""),
            {"id": UUID(delivery["id"]), "token": token},
        )
        conn.execute(
            text("""UPDATE external_delivery_parts
                    SET status='sending', attempts=1
                    WHERE delivery_id=:id"""),
            {"id": UUID(delivery["id"])},
        )
    code = (
        "import time\n"
        "from nexus.database import DEMO_SPACE\n"
        "from nexus import locks\n"
        "with locks.session_lock(DEMO_SPACE):\n"
        "    print('LOCKED', flush=True)\n"
        "    time.sleep(120)\n"
    )
    env = os.environ.copy()
    env.pop("TELEGRAM_BOT_TOKEN", None)
    process = subprocess.Popen(
        [sys.executable, "-c", code],
        cwd=Path.cwd(),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout is not None
        line = process.stdout.readline()
        if line.strip() != "LOCKED":
            error = process.stderr.read() if process.stderr else ""
            raise AssertionError(f"Helper process did not lock: {line!r} {error}")
        assert deliveries.recover_stale(DEMO_SPACE) == 0
        process.kill()
        process.wait(timeout=10)
        recovered = 0
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            recovered = deliveries.recover_stale(DEMO_SPACE)
            if recovered:
                break
            time.sleep(0.05)
        assert recovered == 1
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
    unknown = request(f"deliveries/{delivery['id']}").json()
    assert unknown["status"] == "unknown"
    assert unknown["parts"][0]["uncertainty_id"]
    ready = _run_reconcile(
        delivery,
        outcome="not_delivered",
        uncertainty_id=unknown["parts"][0]["uncertainty_id"],
        key="process-death-reconcile",
    ).json()
    assert ready["status"] == "ready"
    delivered = attempt(delivery, key="process-death-send")
    assert delivered["status"] == "delivered"
    assert len(fake.sends) == 1


def test_worker_loss_releases_dispatch_ownership_for_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch, fake=FakeClient(me=MeResult(True, 111, "bot_a")))
    verify_enable()
    approved = approve(telegram_proposal(inbox(), "Recover after loss"))
    delivery = create_delivery(approved)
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
    assert deliveries.recover_stale(DEMO_SPACE) == 1
    unknown = request(f"deliveries/{delivery['id']}").json()
    assert unknown["status"] == "unknown" and unknown["parts"][0]["uncertainty_id"]
    ready = _run_reconcile(
        delivery,
        outcome="not_delivered",
        uncertainty_id=unknown["parts"][0]["uncertainty_id"],
        key="after-loss-reconcile",
    ).json()
    assert ready["status"] == "ready"
    sent = attempt(delivery, key="after-loss-send")
    assert sent["status"] == "delivered"
    assert len(fake.sends) == 1


@pytest.mark.parametrize(
    "first_result",
    [
        SendResult("delivered", message_id=777, http_status=200),
        SendResult("unknown", error_code="request_timeout"),
    ],
)
def test_invalid_credentials_second_attempt_preserves_active_send(
    monkeypatch: pytest.MonkeyPatch, first_result: SendResult
) -> None:
    message = "Часть сообщения 😀\n" * 250
    assert len(telegram.split_message(message)) >= 2
    started, release = Event(), Event()

    def hold(chat_id: str, text: str) -> None:
        started.set()
        assert release.wait(10)

    fake = install(
        monkeypatch,
        fake=FakeClient(send_results=[first_result], on_send=hold, me=MeResult(True, 111, "bot_a")),
    )
    verify_enable()
    approved = approve(telegram_proposal(inbox(), message))
    delivery = create_delivery(approved)
    worker_result: dict[str, object] = {}

    def worker() -> None:
        try:
            worker_result["value"] = deliveries.attempt(
                DEMO_SPACE,
                UUID(delivery["id"]),
                Command(idempotency_key="active-send"),
            )
        except BaseException as error:
            worker_result["error"] = error

    thread = Thread(target=worker, daemon=True)
    thread.start()
    assert started.wait(10)
    invalid = FakeClient(me=MeResult(False, error_code="invalid_credentials", http_status=401))
    monkeypatch.setattr(telegram, "transport", lambda settings: invalid)
    second = request(
        f"deliveries/{delivery['id']}/attempt", {"idempotency_key": "invalid-second"}
    ).json()
    assert second["status"] == "sending"
    assert invalid.sends == []
    status = request("integrations/telegram/status").json()
    assert status["status"] in {"unverified", "disabled"}
    assert status["destination"] is None
    release.set()
    thread.join(10)
    assert not thread.is_alive()
    if "error" in worker_result:
        raise worker_result["error"]  # type: ignore[misc]
    result = worker_result["value"]
    assert isinstance(result, dict)
    assert len(fake.sends) == 1
    if first_result.status == "delivered":
        assert result["status"] == "cancelled"
        assert result["parts"][0]["status"] == "delivered"
        assert result["parts"][0]["provider_message_id"] == 777
        assert result["parts"][1]["status"] == "cancelled"
    else:
        assert result["status"] == "unknown"
        assert result["parts"][0]["status"] == "unknown"
        assert result["parts"][0]["uncertainty_id"]
        assert result["parts"][1]["status"] == "pending"
        monkeypatch.setattr(telegram, "transport", lambda settings: fake)
        duplicate = attempt(delivery, key="after-invalid")
        assert duplicate["status"] == "unknown"
        assert len(fake.sends) == 1
        reconciled = _run_reconcile(
            delivery,
            outcome="delivered",
            uncertainty_id=str(result["parts"][0]["uncertainty_id"]),
            key="reconcile-after-invalid",
        ).json()
        assert reconciled["status"] == "ready"
        assert reconciled["parts"][0]["status"] == "delivered"
        blocked = attempt(delivery, key="after-invalid-reconcile")
        assert blocked["status"] == "cancelled"
        assert len(fake.sends) == 1


def test_upgrade_from_0013_ignores_shared_cursor_for_verified_bot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = database()
    original_url = original.url
    admin = create_engine(
        original_url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
    )
    name = "nexus_n16_" + uuid4().hex[:12]
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    temp_url = original_url.set(database=name)
    old_env = os.environ.get("NEXUS_DATABASE_URL")
    try:
        monkeypatch.setenv("NEXUS_DATABASE_URL", temp_url.render_as_string(hide_password=False))
        database.cache_clear()
        cfg = Config("alembic.ini")
        alembic_command.upgrade(cfg, "0013")
        with database().begin() as conn:
            conn.execute(
                text("""INSERT INTO integration_connections(workspace_id,provider,status,
                           generation,bot_id,bot_username,verified_at)
                        VALUES (:ws,'telegram','disabled',1,222,'bot_b',clock_timestamp())"""),
                {"ws": DEMO_SPACE},
            )
            conn.execute(
                text("""INSERT INTO telegram_updates(workspace_id,update_id,kind,status,command)
                        VALUES (:ws,5000,'message','accepted','/start')"""),
                {"ws": DEMO_SPACE},
            )
            conn.execute(
                text("""INSERT INTO telegram_poll_state(workspace_id,last_update_id)
                        VALUES (:ws,5000)"""),
                {"ws": DEMO_SPACE},
            )
        alembic_command.upgrade(cfg, "head")
        assert SCHEMA == "0015"
        with database().connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM telegram_updates")) == 0
            assert conn.scalar(text("SELECT count(*) FROM telegram_poll_state")) == 0
            assert conn.scalar(text("SELECT count(*) FROM telegram_updates_legacy")) == 1
            assert conn.scalar(text("SELECT count(*) FROM telegram_poll_state_legacy")) == 1
        fake = FakeClient(
            me=MeResult(True, 222, "bot_b"),
            updates=[
                {"update_id": 42, "message": {"chat": {"id": int(CHAT)}, "text": "/start"}},
                {"update_id": 5000, "message": {"chat": {"id": int(CHAT)}, "text": "/start"}},
            ],
        )
        settings = telegram.Config(
            token="333333333:" + "C" * 35,
            allowed_chat_id=CHAT,
            webhook_secret=SECRET,
            delivery_enabled=True,
            polling_enabled=True,
        )
        assert (
            telegram.poll_once(DEMO_SPACE, settings=settings, client=cast(telegram.Client, fake))
            == 2
        )
        assert fake.offsets == [None]
        with database().connect() as conn:
            rows = conn.execute(
                text("""SELECT update_id, status FROM telegram_updates
                        WHERE bot_id=222 ORDER BY update_id""")
            ).all()
            assert rows == [(42, "accepted"), (5000, "accepted")]
            assert (
                conn.scalar(text("SELECT last_update_id FROM telegram_poll_state WHERE bot_id=222"))
                == 5000
            )
            store = Store(conn, DEMO_SPACE)
            listed = telegram.updates(store, 10, 0)
            assert any(item["source"] == "legacy" and item["update_id"] == 5000 for item in listed)
        assert (
            telegram.poll_once(DEMO_SPACE, settings=settings, client=cast(telegram.Client, fake))
            == 2
        )
        assert fake.offsets[-1] == 5001
        with database().connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM telegram_updates WHERE bot_id=222")) == 2
    finally:
        database.cache_clear()
        if old_env is None:
            os.environ.pop("NEXUS_DATABASE_URL", None)
        else:
            os.environ["NEXUS_DATABASE_URL"] = old_env
        database.cache_clear()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def test_upgrade_from_0014_archives_guessed_rows_and_clears_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = database()
    original_url = original.url
    admin = create_engine(
        original_url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
    )
    name = "nexus_n16_" + uuid4().hex[:12]
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    temp_url = original_url.set(database=name)
    old_env = os.environ.get("NEXUS_DATABASE_URL")
    try:
        monkeypatch.setenv("NEXUS_DATABASE_URL", temp_url.render_as_string(hide_password=False))
        database.cache_clear()
        cfg = Config("alembic.ini")
        alembic_command.upgrade(cfg, "0014")
        with database().begin() as conn:
            conn.execute(
                text("""INSERT INTO telegram_updates
                        (workspace_id,bot_id,update_id,kind,status,command)
                        VALUES (:ws,222,5000,'message','accepted','/start')"""),
                {"ws": DEMO_SPACE},
            )
            conn.execute(
                text("""INSERT INTO telegram_poll_state
                        (workspace_id,bot_id,last_update_id,last_update_at)
                        VALUES (:ws,222,5000,clock_timestamp())"""),
                {"ws": DEMO_SPACE},
            )
        alembic_command.upgrade(cfg, "head")
        with database().connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM telegram_updates")) == 0
            assert conn.scalar(text("SELECT count(*) FROM telegram_poll_state")) == 0
            legacy = conn.execute(
                text("SELECT legacy_bot_id,update_id FROM telegram_updates_legacy")
            ).all()
            assert legacy == [(222, 5000)]
            legacy_state = conn.execute(
                text("SELECT legacy_bot_id,last_update_id FROM telegram_poll_state_legacy")
            ).all()
            assert legacy_state == [(222, 5000)]
    finally:
        database.cache_clear()
        if old_env is None:
            os.environ.pop("NEXUS_DATABASE_URL", None)
        else:
            os.environ["NEXUS_DATABASE_URL"] = old_env
        database.cache_clear()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
