from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import text

from .database import StorageError, database
from .storage import Store


def _name(workspace: UUID) -> str:
    return f"nexus:telegram-dispatch:{workspace}"


def try_lock(store: Store) -> bool:
    acquired = bool(
        store.conn.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:name, 0))"),
            {"name": _name(store.workspace)},
        )
    )
    if not acquired:
        return False
    in_flight = store.conn.scalar(
        text("""SELECT EXISTS (
                    SELECT 1 FROM external_deliveries
                    WHERE workspace_id=:space AND status='sending'
                      AND lease_until IS NOT NULL AND lease_until > clock_timestamp()
                )"""),
        {"space": store.workspace},
    )
    return not bool(in_flight)


def require_lock(store: Store) -> None:
    if not try_lock(store):
        raise StorageError(
            409,
            "delivery_in_progress",
            "A Telegram delivery is already in progress. Retry after it resolves",
        )


@contextmanager
def session_lock(workspace: UUID) -> Iterator[None]:
    with database().connect() as conn:
        acquired = conn.scalar(
            text("SELECT pg_try_advisory_lock(hashtextextended(:name, 0))"),
            {"name": _name(workspace)},
        )
        if not acquired:
            raise StorageError(
                409,
                "delivery_in_progress",
                "A Telegram delivery is already in progress. Retry after it resolves",
            )
        try:
            conn.commit()
            yield
        finally:
            try:
                conn.execute(
                    text("SELECT pg_advisory_unlock(hashtextextended(:name, 0))"),
                    {"name": _name(workspace)},
                )
                conn.commit()
            except Exception:
                conn.rollback()
