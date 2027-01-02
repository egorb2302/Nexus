import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from . import locks
from .database import DEMO_SPACE, StorageError, database, unavailable
from .revisions import Command, Document, digest
from .storage import Store

logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

PART_LIMIT = 4096
CHAT_PATTERN = re.compile(r"^-?[0-9]{1,20}$")
SECRET_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,256}$")
TOKEN_PATTERN = re.compile(r"^[0-9]{1,32}:[A-Za-z0-9_-]{20,128}$")
MAX_WEBHOOK_BYTES = 64 * 1024
ALLOWED_COMMAND = "/start"
type SendStatus = Literal["delivered", "retryable", "permanent", "unknown"]


class InvalidUpdate(Exception):
    pass


class PollingConflict(Exception):
    pass


@dataclass(frozen=True)
class Config:
    token: str
    allowed_chat_id: str | None
    webhook_secret: str | None
    delivery_enabled: bool
    polling_enabled: bool
    timeout: float = 10.0

    @property
    def token_valid(self) -> bool:
        return bool(TOKEN_PATTERN.fullmatch(self.token))

    @property
    def allowlist_valid(self) -> bool:
        return bool(self.allowed_chat_id and CHAT_PATTERN.fullmatch(self.allowed_chat_id))

    @property
    def secret_valid(self) -> bool:
        return bool(self.webhook_secret and SECRET_PATTERN.fullmatch(self.webhook_secret))


def config() -> Config:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    allowed = os.getenv("TELEGRAM_ALLOWED_CHAT_ID", "").strip() or None
    secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip() or None
    return Config(
        token=token,
        allowed_chat_id=allowed if allowed and CHAT_PATTERN.fullmatch(allowed) else None,
        webhook_secret=secret if secret and SECRET_PATTERN.fullmatch(secret) else None,
        delivery_enabled=os.getenv("TELEGRAM_DELIVERY_ENABLED") == "1",
        polling_enabled=os.getenv("TELEGRAM_POLLING_ENABLED") == "1",
    )


@dataclass(frozen=True)
class SendResult:
    status: SendStatus
    message_id: int | None = None
    error_code: str | None = None
    http_status: int | None = None
    retry_after: int | None = None


@dataclass(frozen=True)
class MeResult:
    ok: bool
    bot_id: int | None = None
    username: str | None = None
    error_code: str | None = None
    http_status: int | None = None


@dataclass(frozen=True)
class WebhookResult:
    ok: bool
    has_webhook: bool = False
    pending_count: int = 0
    error_code: str | None = None
    http_status: int | None = None


@dataclass(frozen=True)
class UpdatesResult:
    ok: bool
    updates: tuple[Document, ...] = ()
    error_code: str | None = None
    http_status: int | None = None


@dataclass(frozen=True)
class IncomingUpdate:
    update_id: int
    kind: str
    chat_id: int | None
    command: str | None
    has_text: bool


class Client:
    def __init__(self, settings: Config, http: httpx.Client | None = None):
        self.settings = settings
        self.http = http or httpx.Client(
            timeout=httpx.Timeout(settings.timeout),
            trust_env=False,
            follow_redirects=False,
        )

    def close(self) -> None:
        self.http.close()

    def _url(self, method: str) -> str:
        return f"https://api.telegram.org/bot{self.settings.token}/{method}"

    def _call(self, method: str, payload: Document) -> tuple[Any, int | None, str | None]:
        try:
            response = self.http.post(self._url(method), json=payload)
        except httpx.ConnectTimeout:
            return None, None, "connect_timeout"
        except httpx.ConnectError, httpx.ProxyError, httpx.UnsupportedProtocol:
            return None, None, "connection_failed"
        except httpx.PoolTimeout:
            return None, None, "connection_failed"
        except httpx.TimeoutException:
            return None, None, "request_timeout"
        except httpx.HTTPError, httpx.InvalidURL:
            return None, None, "network_error"
        except Exception:
            return None, None, "transport_error"
        try:
            data = response.json()
        except ValueError:
            return None, response.status_code, "invalid_provider_response"
        if not isinstance(data, dict):
            return None, response.status_code, "invalid_provider_response"
        return data, response.status_code, None

    @staticmethod
    def _description(data: Document) -> str:
        return str(data.get("description", "")).lower()

    @classmethod
    def _permanent_code(cls, data: Document, status: int | None) -> str:
        description = cls._description(data)
        mappings = (
            ("chat not found", "chat_not_found"),
            ("bot was blocked", "bot_blocked"),
            ("blocked by the user", "bot_blocked"),
            ("bot was kicked", "chat_unavailable"),
            ("can't initiate conversation", "chat_unavailable"),
            ("user is deactivated", "chat_unavailable"),
            ("not enough rights", "chat_unavailable"),
            ("chat_write_forbidden", "chat_unavailable"),
            ("have no rights", "chat_unavailable"),
            ("message is too long", "message_too_long"),
            ("text is empty", "invalid_payload"),
            ("message text is empty", "invalid_payload"),
            ("text must be non-empty", "invalid_payload"),
        )
        for needle, code in mappings:
            if needle in description:
                return code
        if status == 401:
            return "invalid_credentials"
        if status == 403:
            return "forbidden"
        if status == 404:
            return "method_not_found"
        return "telegram_client_error"

    def send_message(self, chat_id: str, text: str) -> SendResult:
        data, status, failure = self._call(
            "sendMessage",
            {"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
        )
        if failure in {"connect_timeout", "connection_failed"}:
            return SendResult("retryable", error_code=failure)
        if failure is not None:
            return SendResult("unknown", error_code=failure, http_status=status)
        assert data is not None
        if status == 429 or data.get("error_code") == 429:
            parameters = data.get("parameters")
            retry = parameters.get("retry_after") if isinstance(parameters, dict) else None
            valid_retry = isinstance(retry, int) and not isinstance(retry, bool) and retry > 0
            retry_after = retry if valid_retry else 1
            return SendResult(
                "retryable", error_code="rate_limited", http_status=429, retry_after=retry_after
            )
        if status == 200 and data.get("ok") is True:
            result = data.get("result")
            message_id = result.get("message_id") if isinstance(result, dict) else None
            if isinstance(message_id, int) and not isinstance(message_id, bool) and message_id > 0:
                return SendResult("delivered", message_id=message_id, http_status=200)
            return SendResult("unknown", error_code="invalid_provider_response", http_status=200)
        if status is not None and status >= 500:
            return SendResult("unknown", error_code="telegram_server_error", http_status=status)
        code = self._permanent_code(data, status)
        return SendResult("permanent", error_code=code, http_status=status)

    def get_me(self) -> MeResult:
        data, status, failure = self._call("getMe", {})
        if failure is not None or data is None:
            return MeResult(False, error_code=failure or "telegram_error", http_status=status)
        if status != 200 or data.get("ok") is not True:
            return MeResult(
                False, error_code=self._permanent_code(data, status), http_status=status
            )
        result = data.get("result")
        if not isinstance(result, dict):
            return MeResult(False, error_code="invalid_provider_response", http_status=status)
        bot_id = result.get("id")
        username = result.get("username")
        if (
            not isinstance(bot_id, int)
            or isinstance(bot_id, bool)
            or not isinstance(username, str)
            or not result.get("is_bot")
        ):
            return MeResult(False, error_code="invalid_provider_response", http_status=status)
        return MeResult(True, bot_id=bot_id, username=username, http_status=status)

    def get_webhook_info(self) -> WebhookResult:
        data, status, failure = self._call("getWebhookInfo", {})
        if failure is not None or data is None:
            return WebhookResult(False, error_code=failure or "telegram_error", http_status=status)
        if status != 200 or data.get("ok") is not True:
            return WebhookResult(
                False, error_code=self._permanent_code(data, status), http_status=status
            )
        result = data.get("result")
        if not isinstance(result, dict):
            return WebhookResult(False, error_code="invalid_provider_response", http_status=status)
        pending = result.get("pending_update_count", 0)
        return WebhookResult(
            True,
            has_webhook=bool(result.get("url")),
            pending_count=pending if isinstance(pending, int) and pending >= 0 else 0,
            http_status=status,
        )

    def get_updates(self, offset: int | None) -> UpdatesResult:
        payload: Document = {
            "timeout": 1,
            "allowed_updates": ["message"],
            "limit": 100,
        }
        if offset is not None:
            payload["offset"] = offset
        data, status, failure = self._call("getUpdates", payload)
        if failure is not None or data is None:
            return UpdatesResult(False, error_code=failure or "telegram_error", http_status=status)
        if status == 409 or data.get("error_code") == 409:
            return UpdatesResult(False, error_code="conflict_webhook", http_status=409)
        if status != 200 or data.get("ok") is not True:
            code = self._permanent_code(data, status)
            return UpdatesResult(False, error_code=code, http_status=status)
        result = data.get("result")
        if not isinstance(result, list):
            return UpdatesResult(False, error_code="invalid_provider_response", http_status=status)
        updates = tuple(item for item in result if isinstance(item, dict))
        return UpdatesResult(True, updates=updates, http_status=status)


def transport(settings: Config) -> Client:
    return Client(settings)


def split_message(message: str, limit: int = PART_LIMIT) -> list[str]:
    if not message:
        raise ValueError("Message cannot be empty")
    if limit < 2:
        raise ValueError("Limit is too small")
    parts: list[str] = []
    remaining = message
    while len(remaining.encode("utf-16-le")) // 2 > limit:
        units = 0
        cut = 0
        for char in remaining:
            width = len(char.encode("utf-16-le")) // 2
            if units + width > limit:
                break
            units += width
            cut += 1
        segment = remaining[:cut]
        boundary = segment.rfind("\n")
        if boundary >= cut // 2:
            segment = segment[: boundary + 1]
            cut = len(segment)
        parts.append(segment)
        remaining = remaining[cut:]
    if remaining:
        parts.append(remaining)
    return parts


def parse_update(raw: Any) -> IncomingUpdate:
    if not isinstance(raw, dict):
        raise InvalidUpdate("invalid_update")
    update_id = raw.get("update_id")
    if (
        not isinstance(update_id, int)
        or isinstance(update_id, bool)
        or update_id < 0
        or update_id > 9223372036854775807
    ):
        raise InvalidUpdate("invalid_update")
    if "message" in raw:
        message = raw["message"]
        if not isinstance(message, dict):
            raise InvalidUpdate("invalid_message")
        chat = message.get("chat")
        if not isinstance(chat, dict):
            raise InvalidUpdate("invalid_message")
        chat_id = chat.get("id")
        if (
            not isinstance(chat_id, int)
            or isinstance(chat_id, bool)
            or not -9223372036854775808 <= chat_id <= 9223372036854775807
        ):
            raise InvalidUpdate("invalid_message")
        text = message.get("text")
        if text is not None and not isinstance(text, str):
            raise InvalidUpdate("invalid_message")
        if isinstance(text, str) and len(text) > 4096:
            raise InvalidUpdate("invalid_message")
        has_text = isinstance(text, str)
        command: str | None = None
        if isinstance(text, str) and text.lstrip().startswith("/"):
            token = text.split(maxsplit=1)[0].lower()
            prefix = token.split("@", 1)[0]
            command = prefix if re.fullmatch(r"/[a-z0-9_]{1,32}", prefix) else "/unknown"
        return IncomingUpdate(update_id, "message", chat_id, command, has_text)
    extras = [key for key in raw if key != "update_id"]
    if len(extras) == 1 and isinstance(extras[0], str) and re.fullmatch(r"[a-z_]{1,64}", extras[0]):
        return IncomingUpdate(update_id, extras[0], None, None, False)
    return IncomingUpdate(update_id, "unknown", None, None, False)


def _advance_poll_state(store: Store, bot_id: int, update_id: int) -> None:
    store.conn.execute(
        text("""INSERT INTO telegram_poll_state
                (workspace_id, bot_id, last_update_id, last_update_at, updated_at)
                VALUES (:space, :bot, :id, clock_timestamp(), clock_timestamp())
                ON CONFLICT (workspace_id, bot_id) DO UPDATE
                SET last_update_id=GREATEST(
                        telegram_poll_state.last_update_id, EXCLUDED.last_update_id),
                    last_update_at=clock_timestamp(),
                    updated_at=clock_timestamp()"""),
        {"space": store.workspace, "bot": bot_id, "id": update_id},
    )


def process_update(
    store: Store, raw: Any, settings: Config | None = None, *, bot_id: int
) -> Document:
    update = parse_update(raw)
    settings = settings or config()
    if update.kind != "message":
        status = "unsupported"
    elif (
        settings.allowed_chat_id is None
        or update.chat_id is None
        or str(update.chat_id) != settings.allowed_chat_id
    ):
        status = "unauthorized"
    elif update.command is not None:
        status = "accepted" if update.command == ALLOWED_COMMAND else "rejected"
    else:
        status = "ignored"
    inserted = store.conn.scalar(
        text("""INSERT INTO telegram_updates
                (workspace_id, bot_id, update_id, kind, status, command)
                VALUES (:space, :bot, :id, :kind, :status, :command)
                ON CONFLICT DO NOTHING RETURNING update_id"""),
        {
            "space": store.workspace,
            "bot": bot_id,
            "id": update.update_id,
            "kind": update.kind,
            "status": status,
            "command": update.command,
        },
    )
    if inserted is None:
        return {
            "bot_id": bot_id,
            "update_id": update.update_id,
            "status": "duplicate",
            "duplicate": True,
        }
    return {"bot_id": bot_id, "update_id": update.update_id, "status": status, "duplicate": False}


def connection_row(store: Store, *, lock: bool = False) -> Document | None:
    sql = """SELECT workspace_id, provider, connection_id, status, generation, bot_id,
                    bot_username, destination_chat_id, destination_label, verified_at,
                    webhook_present, webhook_checked_at, enabled_at, disabled_at, revoked_at,
                    last_error_code, last_error_at, updated_at
             FROM integration_connections WHERE workspace_id=:space AND provider='telegram'"""
    row = (
        store.conn.execute(text(sql + (" FOR UPDATE" if lock else "")), {"space": store.workspace})
        .mappings()
        .one_or_none()
    )
    return dict(row) if row else None


def state(store: Store) -> Document:
    settings = config()
    row = connection_row(store)
    if not settings.token_valid:
        status = "not_configured"
    elif row is None or row["verified_at"] is None:
        status = "unverified"
    else:
        status = row["status"]
    return {
        "provider": "telegram",
        "configured": settings.token_valid,
        "allowlist_configured": settings.allowlist_valid,
        "live_delivery_enabled": settings.delivery_enabled,
        "polling_enabled": settings.polling_enabled,
        "webhook_secret_configured": settings.secret_valid,
        "input_mode": "polling"
        if settings.polling_enabled
        else "webhook"
        if settings.secret_valid
        else "disabled",
        "status": status,
        "connection_id": row["connection_id"] if row else None,
        "generation": row["generation"] if row else None,
        "bot": {"id": row["bot_id"], "username": row["bot_username"]}
        if row and row["bot_id"] is not None
        else None,
        "destination": {
            "chat_id": row["destination_chat_id"],
            "label": row["destination_label"],
        }
        if row and row["destination_chat_id"]
        else None,
        "verified_at": row["verified_at"] if row else None,
        "webhook_present": row["webhook_present"] if row else None,
        "webhook_checked_at": row["webhook_checked_at"] if row else None,
        "enabled_at": row["enabled_at"] if row else None,
        "disabled_at": row["disabled_at"] if row else None,
        "revoked_at": row["revoked_at"] if row else None,
        "last_error_code": row["last_error_code"] if row else None,
        "last_error_at": row["last_error_at"] if row else None,
        "updated_at": row["updated_at"] if row else None,
    }


def _expire_telegram_approvals(store: Store) -> None:
    store.conn.execute(
        text("""UPDATE approvals SET status='expired'
                WHERE workspace_id=:space AND provider='telegram'
                  AND status IN ('pending','approved')"""),
        {"space": store.workspace},
    )


def cancel_pending_deliveries(store: Store, reason: str) -> None:
    ids = store.conn.scalars(
        text("""UPDATE external_deliveries
                SET status='cancelled', error_code=:reason, next_attempt_at=NULL,
                    completed_at=clock_timestamp(), updated_at=clock_timestamp(),
                    attempt_token=NULL, lease_until=NULL
                WHERE workspace_id=:space AND status IN ('ready','retryable')
                RETURNING delivery_id"""),
        {"space": store.workspace, "reason": reason},
    ).all()
    for delivery in ids:
        store.conn.execute(
            text("""UPDATE external_delivery_parts SET status='cancelled',
                       updated_at=clock_timestamp()
                    WHERE workspace_id=:space AND delivery_id=:id AND status='pending'"""),
            {"space": store.workspace, "id": delivery},
        )
        sequence = store.conn.scalar(
            text("""SELECT COALESCE(max(sequence), 0) + 1 FROM external_delivery_events
                    WHERE workspace_id=:space AND delivery_id=:id"""),
            {"space": store.workspace, "id": delivery},
        )
        store.conn.execute(
            text("""INSERT INTO external_delivery_events
                    (workspace_id, delivery_id, sequence, status, error_code)
                    VALUES (:space, :id, :seq, 'cancelled', :reason)"""),
            {"space": store.workspace, "id": delivery, "seq": sequence, "reason": reason},
        )


def fail_closed_connection(store: Store, reason: str) -> None:
    row = connection_row(store, lock=True)
    if row is None:
        return
    _expire_telegram_approvals(store)
    cancel_pending_deliveries(store, reason)
    if (
        row["status"] == "disabled"
        and row["last_error_code"] == reason
        and row["destination_chat_id"] is None
        and row["verified_at"] is None
    ):
        return
    store.conn.execute(
        text("""UPDATE integration_connections
                SET status='disabled', generation=generation+1, destination_chat_id=NULL,
                    destination_label=NULL, enabled_at=NULL, disabled_at=clock_timestamp(),
                    revoked_at=NULL, verified_at=NULL, last_error_code=:reason,
                    last_error_at=clock_timestamp(), updated_at=clock_timestamp()
                WHERE workspace_id=:space AND provider='telegram'"""),
        {"space": store.workspace, "reason": reason},
    )


def _apply_verify(store: Store, me: MeResult, info: WebhookResult) -> Document:
    locks.require_lock(store)
    row = connection_row(store, lock=True)
    identity_changed = bool(
        row
        and row["bot_id"] is not None
        and (row["bot_id"] != me.bot_id or row["bot_username"] != me.username)
    )
    if row is None:
        store.conn.execute(
            text("""INSERT INTO integration_connections
                    (workspace_id, provider, status, generation, bot_id, bot_username,
                     verified_at, webhook_present, webhook_checked_at, updated_at)
                    VALUES (:space, 'telegram', 'disabled', 1, :bot_id, :username,
                            clock_timestamp(), :webhook, clock_timestamp(), clock_timestamp())"""),
            {
                "space": store.workspace,
                "bot_id": me.bot_id,
                "username": me.username,
                "webhook": info.has_webhook,
            },
        )
    else:
        reset = identity_changed or row["status"] == "revoked"
        now = store.conn.scalar(text("SELECT clock_timestamp()"))
        generation = int(row["generation"]) + (1 if reset else 0)
        status = "disabled" if reset else row["status"]
        destination = None if reset else row["destination_chat_id"]
        label = None if reset else row["destination_label"]
        disabled_at = now if reset else row["disabled_at"]
        revoked_at = None if reset else row["revoked_at"]
        if reset:
            _expire_telegram_approvals(store)
            cancel_pending_deliveries(
                store, "connection_changed" if identity_changed else "connection_revoked"
            )
        store.conn.execute(
            text("""UPDATE integration_connections
                    SET bot_id=:bot_id, bot_username=:username, verified_at=clock_timestamp(),
                        webhook_present=:webhook, webhook_checked_at=clock_timestamp(),
                        generation=:generation, status=:status,
                        destination_chat_id=:destination, destination_label=:label,
                        disabled_at=:disabled_at, revoked_at=:revoked_at,
                        last_error_code=CASE WHEN :reset THEN NULL ELSE last_error_code END,
                        updated_at=clock_timestamp()
                    WHERE workspace_id=:space AND provider='telegram'"""),
            {
                "space": store.workspace,
                "bot_id": me.bot_id,
                "username": me.username,
                "webhook": info.has_webhook,
                "generation": generation,
                "status": status,
                "destination": destination,
                "label": label,
                "disabled_at": disabled_at,
                "revoked_at": revoked_at,
                "reset": reset,
            },
        )
    return state(store)


def verify(workspace: UUID, body: Command) -> Document:
    settings = config()
    if not settings.token_valid:
        raise StorageError(409, "not_configured", "Telegram bot credentials are not configured")
    client = transport(settings)
    try:
        me = client.get_me()
        if not me.ok or me.bot_id is None or me.username is None:
            raise StorageError(
                502, me.error_code or "verification_failed", "Telegram bot verification failed"
            )
        info = client.get_webhook_info()
        if not info.ok:
            raise StorageError(
                502,
                info.error_code or "webhook_check_failed",
                "Telegram webhook configuration could not be checked",
            )
    finally:
        client.close()
    try:
        with database().begin() as conn:
            store = Store(conn, workspace)
            return store.once("telegram-verify", body, lambda: _apply_verify(store, me, info))
    except OperationalError:
        raise unavailable() from None


def enable(store: Store, body: Command) -> Document:
    settings = config()

    def apply() -> Document:
        if not settings.token_valid:
            raise StorageError(409, "not_configured", "Telegram bot credentials are not configured")
        if not settings.delivery_enabled:
            raise StorageError(
                409,
                "live_delivery_disabled",
                "Live Telegram delivery is disabled in the server configuration",
            )
        if not settings.allowlist_valid or settings.allowed_chat_id is None:
            raise StorageError(
                409, "allowlist_missing", "Set an explicit Telegram chat allowlist before enabling"
            )
        locks.require_lock(store)
        row = connection_row(store, lock=True)
        if row is None or row["verified_at"] is None:
            raise StorageError(409, "verification_required", "Verify the Telegram bot first")
        if row["status"] == "revoked":
            raise StorageError(
                409, "rebind_required", "Verify the Telegram bot again before re-enabling"
            )
        if row["status"] == "enabled" and row["destination_chat_id"] == settings.allowed_chat_id:
            return state(store)
        _expire_telegram_approvals(store)
        cancel_pending_deliveries(store, "connection_changed")
        store.conn.execute(
            text("""UPDATE integration_connections
                    SET status='enabled', generation=generation+1,
                        destination_chat_id=:chat, destination_label=:label,
                        enabled_at=clock_timestamp(), disabled_at=NULL, revoked_at=NULL,
                        last_error_code=NULL, last_error_at=NULL, updated_at=clock_timestamp()
                    WHERE workspace_id=:space AND provider='telegram'"""),
            {
                "space": store.workspace,
                "chat": settings.allowed_chat_id,
                "label": f"Telegram chat {settings.allowed_chat_id}",
            },
        )
        return state(store)

    return store.once("telegram-enable", body, apply)


def disable(store: Store, body: Command) -> Document:
    def apply() -> Document:
        locks.require_lock(store)
        row = connection_row(store, lock=True)
        if row is None or row["verified_at"] is None:
            raise StorageError(409, "not_configured", "Telegram is not verified")
        if row["status"] != "enabled":
            return state(store)
        _expire_telegram_approvals(store)
        cancel_pending_deliveries(store, "connection_disabled")
        store.conn.execute(
            text("""UPDATE integration_connections
                    SET status='disabled', generation=generation+1, enabled_at=NULL,
                        disabled_at=clock_timestamp(), updated_at=clock_timestamp()
                    WHERE workspace_id=:space AND provider='telegram'"""),
            {"space": store.workspace},
        )
        return state(store)

    return store.once("telegram-disable", body, apply)


def revoke(store: Store, body: Command) -> Document:
    def apply() -> Document:
        locks.require_lock(store)
        row = connection_row(store, lock=True)
        if row is None or row["verified_at"] is None:
            raise StorageError(409, "not_configured", "Telegram is not verified")
        if row["status"] == "revoked":
            return state(store)
        _expire_telegram_approvals(store)
        cancel_pending_deliveries(store, "connection_revoked")
        store.conn.execute(
            text("""UPDATE integration_connections
                    SET status='revoked', generation=generation+1, destination_chat_id=NULL,
                        destination_label=NULL, enabled_at=NULL, revoked_at=clock_timestamp(),
                        updated_at=clock_timestamp()
                    WHERE workspace_id=:space AND provider='telegram'"""),
            {"space": store.workspace},
        )
        return state(store)

    return store.once("telegram-revoke", body, apply)


def updates(store: Store, limit: int, offset: int) -> list[Document]:
    rows = store.conn.execute(
        text("""SELECT bot_id, update_id, kind, status, command, created_at, source
                FROM (
                    SELECT bot_id, update_id, kind, status, command, created_at,
                           'live' AS source
                    FROM telegram_updates WHERE workspace_id=:space
                    UNION ALL
                    SELECT legacy_bot_id AS bot_id, update_id, kind, status, command,
                           created_at, 'legacy' AS source
                    FROM telegram_updates_legacy WHERE workspace_id=:space
                ) combined
                ORDER BY created_at DESC, update_id DESC, bot_id DESC
                LIMIT :take OFFSET :skip"""),
        {"space": store.workspace, "take": limit, "skip": offset},
    )
    return [dict(row) for row in rows.mappings()]


def _poll_bot(workspace: UUID, client: Client) -> int | None:
    me = client.get_me()
    if not me.ok or me.bot_id is None or me.username is None:
        if me.error_code == "invalid_credentials":
            with database().begin() as conn:
                fail_closed_connection(Store(conn, workspace), "invalid_credentials")
        return None
    with database().begin() as conn:
        store = Store(conn, workspace)
        row = connection_row(store)
        if row is None or row["verified_at"] is None or row["bot_id"] is None:
            return None
        if row["bot_id"] != me.bot_id or row["bot_username"] != me.username:
            fail_closed_connection(store, "bot_identity_mismatch")
            return None
    return int(me.bot_id)


def poll_once(
    workspace: UUID = DEMO_SPACE,
    *,
    settings: Config | None = None,
    client: Client | None = None,
    check_webhook: bool = True,
) -> int:
    settings = settings or config()
    if not settings.token_valid or not settings.polling_enabled:
        return 0
    own = client is None
    client = client or transport(settings)
    try:
        if check_webhook:
            info = client.get_webhook_info()
            if not info.ok:
                return 0
            if info.has_webhook:
                raise PollingConflict("Webhook is configured")
        bot_id = _poll_bot(workspace, client)
        if bot_id is None:
            return 0
        with database().begin() as conn:
            state = (
                conn.execute(
                    text("""SELECT last_update_id,
                               last_update_at <= clock_timestamp()-interval '7 days' AS inactive
                        FROM telegram_poll_state
                        WHERE workspace_id=:space AND bot_id=:bot FOR UPDATE"""),
                    {"space": workspace, "bot": bot_id},
                )
                .mappings()
                .one_or_none()
            )
            last: int | None
            if state is not None and state["inactive"] and int(state["last_update_id"]) > 0:
                conn.execute(
                    text("""UPDATE telegram_poll_state
                            SET last_update_id=0, last_update_at=clock_timestamp(),
                                updated_at=clock_timestamp()
                            WHERE workspace_id=:space AND bot_id=:bot"""),
                    {"space": workspace, "bot": bot_id},
                )
                last = 0
            else:
                last = int(state["last_update_id"]) if state is not None else None
        offset = last + 1 if last else None
        result = client.get_updates(offset)
        if not result.ok:
            if result.error_code == "conflict_webhook":
                raise PollingConflict("Webhook is configured")
            return 0
        max_id: int | None = None
        with database().begin() as conn:
            store = Store(conn, workspace)
            for raw in result.updates:
                candidate = raw.get("update_id") if isinstance(raw, dict) else None
                if isinstance(candidate, int) and not isinstance(candidate, bool):
                    max_id = candidate if max_id is None else max(max_id, candidate)
                try:
                    process_update(store, raw, settings, bot_id=bot_id)
                except InvalidUpdate:
                    pass
            if max_id is not None:
                _advance_poll_state(store, bot_id, max_id)
        return len(result.updates)
    finally:
        if own:
            client.close()


async def polling_forever(workspace: UUID = DEMO_SPACE) -> None:
    settings = config()
    if not settings.token_valid or not settings.polling_enabled:
        return
    while True:
        try:
            await asyncio.to_thread(poll_once, workspace)
        except PollingConflict:
            return
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(1)


def parse_webhook(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError, ValueError:
        raise InvalidUpdate("invalid_json") from None


def digest_text(text: str) -> str:
    return digest({"text": text})
