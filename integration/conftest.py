import os
import secrets
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from nexus import local_files
from nexus.database import SCHEMA, database

IMAGE = (
    "pgvector/pgvector:pg18-trixie@"
    "sha256:63e9cea029fb69c2afb405eadc3e39e40d0619028d7745d203c04fd3352d3f2d"
)


@pytest.fixture
def files(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    sample = Path("examples/sources")
    data = {
        "review.md": (sample / "notes/review.md").read_text(),
        "team.json": (sample / "calendar.json").read_text(),
    }
    monkeypatch.setenv("NEXUS_QUEUE", "1")
    monkeypatch.setenv(
        "NEXUS_SOURCE_FILES", '{"note":"review.md","events":"team.json","absent":"missing.md"}'
    )

    def read(name: str) -> str:
        if name not in data:
            raise OSError("private file detail")
        return data[name]

    monkeypatch.setattr(local_files, "read_file", read)
    return data


def docker(*args: str, **kwargs: str) -> str:
    return subprocess.check_output(
        ["docker", *args], text=True, timeout=120, env={**os.environ, **kwargs}
    ).strip()


@pytest.fixture(scope="session", autouse=True)
def isolated_database() -> Iterator[None]:
    password = secrets.token_hex(24)
    container = docker(
        "run",
        "--rm",
        "-d",
        "-p",
        "127.0.0.1::5432",
        "-e",
        "POSTGRES_PASSWORD",
        "-e",
        "POSTGRES_DB=nexus_test",
        IMAGE,
        POSTGRES_PASSWORD=password,
    )
    try:
        port = docker("port", container, "5432/tcp").split(":")[-1]
        url = f"postgresql+psycopg://postgres:{password}@127.0.0.1:{port}/nexus_test"
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("NEXUS_DATABASE_URL", url)
            database.cache_clear()
            engine = database()
            try:
                for _ in range(60):
                    try:
                        with engine.connect() as conn:
                            assert conn.scalar(text("SELECT current_database()")) == "nexus_test"
                        break
                    except OperationalError:
                        time.sleep(0.5)
                else:
                    pytest.fail("Test PostgreSQL did not become ready")
                config = Config("alembic.ini")
                command.upgrade(config, "head")
                command.downgrade(config, "base")
                command.upgrade(config, "0001")
                marker = uuid4()
                with engine.begin() as conn:
                    conn.execute(
                        text("""INSERT INTO workflows (workspace_id, id, name, graph, layout)
                                VALUES (:space, :id, 'migration probe', '{}', '{}')"""),
                        {"space": uuid4(), "id": marker},
                    )
                command.upgrade(config, "head")
                command.upgrade(config, "head")
                with engine.connect() as conn:
                    assert conn.scalar(text("SELECT version_num FROM alembic_version")) == SCHEMA
                    assert (
                        conn.scalar(text("SELECT name FROM workflows WHERE id=:id"), {"id": marker})
                        == "migration probe"
                    )
                yield
            finally:
                engine.dispose()
                database.cache_clear()
    finally:
        docker("stop", "-t", "5", container)
