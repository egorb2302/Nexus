import os
from functools import cache
from uuid import UUID

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

DEMO_SPACE = UUID("bce876df-11ed-41c4-baff-a7a34e679846")
SCHEMA = "0012"


class StorageError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code


def unavailable() -> StorageError:
    return StorageError(503, "storage_unavailable", "Workflow storage is not ready")


@cache
def database() -> Engine:
    url = os.getenv("NEXUS_DATABASE_URL")
    if not url:
        raise unavailable()
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_timeout=5,
        hide_parameters=True,
        connect_args={"connect_timeout": 3, "options": "-c timezone=UTC -c lock_timeout=5000"},
    )


def check_database() -> None:
    if not os.getenv("NEXUS_DATABASE_URL"):
        return
    try:
        with database().connect() as conn:
            if conn.scalar(text("SELECT version_num FROM alembic_version")) != SCHEMA:
                raise unavailable()
    except SQLAlchemyError:
        raise unavailable() from None
