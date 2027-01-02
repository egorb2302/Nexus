import importlib
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

from sqlalchemy import text

from .database import StorageError, database
from .storage import Store


def _name(workspace: UUID) -> str:
    return f"nexus:telegram-dispatch:{workspace}"


def _lock_path(workspace: UUID) -> Path:
    root = Path(
        os.getenv("NEXUS_DISPATCH_LOCK_DIR")
        or os.path.join(tempfile.gettempdir(), "nexus-dispatch-locks")
    )
    return root / f"{workspace}.lock"


class _FileLock:
    def __init__(self, workspace: UUID):
        self.workspace = workspace
        self.fd: int | None = None

    def acquire(self) -> bool:
        path = _lock_path(self.workspace)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if os.name == "nt":
                msvcrt = importlib.import_module("msvcrt")
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl = importlib.import_module("fcntl")
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self.fd = fd
        return True

    def release(self) -> None:
        fd = self.fd
        self.fd = None
        if fd is None:
            return
        try:
            if os.name == "nt":
                msvcrt = importlib.import_module("msvcrt")
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl = importlib.import_module("fcntl")
                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            os.close(fd)


def _busy() -> StorageError:
    return StorageError(
        409,
        "delivery_in_progress",
        "A Telegram delivery is already in progress. Retry after it resolves",
    )


def try_lock(store: Store) -> bool:
    file_lock = _FileLock(store.workspace)
    if not file_lock.acquire():
        return False
    try:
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
    finally:
        file_lock.release()


def require_lock(store: Store) -> None:
    if not try_lock(store):
        raise _busy()


@contextmanager
def session_lock(workspace: UUID) -> Iterator[None]:
    file_lock = _FileLock(workspace)
    if not file_lock.acquire():
        raise _busy()
    try:
        with database().connect() as conn:
            acquired = conn.scalar(
                text("SELECT pg_try_advisory_lock(hashtextextended(:name, 0))"),
                {"name": _name(workspace)},
            )
            if not acquired:
                raise _busy()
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
                    try:
                        conn.rollback()
                    except Exception:
                        pass
    finally:
        file_lock.release()
