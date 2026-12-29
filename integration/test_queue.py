from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from alembic import command as migrations
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from nexus.database import StorageError, database
from nexus.delivery import Attempt, Delivery, claim, finish, heartbeat, reserve
from nexus.demo import WEEK_ID
from nexus.engine import Work
from nexus.execution import Execution
from nexus.storage import Store
from nexus.worker import deliver

from .test_execution import command, prepare, request


@pytest.fixture(autouse=True)
def enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_QUEUE", "1")


def test_disabled_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    path = prepare(dispatch="background")
    run = request(path).json()
    start = f"versions/{run['workflow_version_id']}/runs"
    monkeypatch.delenv("NEXUS_QUEUE")
    body = dict(
        input_refs=[{"dataset": WEEK_ID, "day": "2026-01-06"}],
        dispatch="background",
        mode="dry_run",
    )
    request(start, dict(body, idempotency_key="disabled"), 503)
    replay = request(start, dict(body, idempotency_key="start"), 202).json()
    assert replay["run_id"] == run["run_id"]
    assert command(path, "cancel") == "cancelled"


def pending(path: str) -> UUID:
    with database().connect() as conn:
        result = conn.scalar(
            text("SELECT id FROM outbox WHERE run_id=:run AND closed_at IS NULL"),
            {"run": UUID(path.split("/")[1])},
        )
        assert isinstance(result, UUID)
        return result


def take(delivery: UUID) -> Attempt:
    with database().begin() as conn:
        result = claim(Store(conn), delivery)
        assert result
        return result


def expire(attempt: Attempt, *, timeout: bool = False) -> None:
    with database().begin() as conn:
        conn.execute(
            text("""UPDATE attempts SET lease_until=statement_timestamp(),
                    deadline_at=CASE WHEN :timeout THEN statement_timestamp() ELSE deadline_at END
                    WHERE token=:token"""),
            {"token": attempt.token, "timeout": timeout},
        )


def test_lost_publish_replays_and_scopes() -> None:
    path = prepare(dispatch="background")
    delivery = pending(path)
    with database().begin() as conn:
        store = Store(conn)
        assert reserve(store) == Delivery(delivery, 10)
        assert reserve(store) is None
        conn.execute(text("UPDATE outbox SET next_send_at=now() WHERE id=:id"), {"id": delivery})
        assert reserve(store) == Delivery(delivery, 10)
        other = Store(conn, uuid4())
        assert reserve(other) is None
        assert claim(other, delivery) is None
        job = Execution(other, UUID(path.split("/")[1]))
        for getter in (job.attempts, job.inbox):
            with pytest.raises(StorageError) as error:
                getter()
            assert error.value.status == 404
    for action in ("step", "execute"):
        request(f"{path}/{action}", {"idempotency_key": "test"}, 409)
    assert command(path, "cancel") == "cancelled"
    deliver(str(delivery))
    assert not request(f"{path}/attempts").json()
    with pytest.raises(DBAPIError, match="Cannot remove background run history"):
        migrations.downgrade(Config("alembic.ini"), "0003")


def test_lease_fence_and_cancel() -> None:
    path = prepare(dispatch="background")
    delivery = pending(path)
    gate = Barrier(2, timeout=10)

    def compete() -> Attempt | None:
        gate.wait()
        with database().begin() as conn:
            return claim(Store(conn), delivery)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(compete) for _ in range(2)]
        winners = [a for f in futures if (a := f.result())]
    assert len(winners) == 1
    old = winners[0]
    with database().begin() as conn:
        assert heartbeat(Store(conn), old.token)
    expire(old)
    with database().begin() as conn:
        assert not heartbeat(Store(conn), old.token)
        assert not finish(Store(conn), old, old.work.evaluate())
    new = take(delivery)
    assert new.work.input_digest == old.work.input_digest
    with database().begin() as conn:
        assert not finish(Store(conn), old, old.work.evaluate())
    assert command(path, "cancel") == "cancelled"
    with database().begin() as conn:
        assert not finish(Store(conn), new, new.work.evaluate())
        assert not heartbeat(Store(conn), new.token)
    assert not request(f"{path}/steps").json()
    assert [a["status"] for a in request(f"{path}/attempts").json()] == ["expired", "cancelled"]


@pytest.mark.parametrize("ordinal", [1, 9])
def test_atomic_result_and_inbox(ordinal: int) -> None:
    path = prepare(dispatch="background")
    for _ in range(ordinal - 1):
        deliver(str(pending(path)))
    delivery = pending(path)
    attempt = take(delivery)
    before = request(f"{path}/events").json()
    with database().connect() as conn:
        assert finish(Store(conn), attempt, attempt.work.evaluate())
        conn.rollback()
    assert request(f"{path}/events").json() == before
    assert pending(path) == delivery and not request(f"{path}/inbox").json()
    assert len(request(f"{path}/steps").json()) == ordinal - 1
    expire(attempt)
    deliver(str(delivery))
    deliver(str(delivery))
    if ordinal == 1:
        assert pending(path) != delivery
        assert command(path, "cancel") == "cancelled"
        return
    run = request(path).json()
    assert run["status"] == "succeeded"
    assert len(request(f"{path}/inbox").json()) == 1
    assert len(request(f"{path}/steps").json()) == 9
    start = f"versions/{run['workflow_version_id']}/runs"
    body = dict(
        idempotency_key="start",
        input_refs=[{"dataset": WEEK_ID, "day": "2026-01-06"}],
        mode="dry_run",
    )
    assert request(start, dict(body, dispatch="background"), 202).json()["run_id"] == run["run_id"]
    request(start, body, 409)


def test_transient_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    path = prepare(dispatch="background")
    deliver(str(pending(path)))
    delivery = pending(path)

    def temporary(work: Work) -> None:
        raise TimeoutError

    with monkeypatch.context() as patch:
        patch.setattr(Work, "evaluate", temporary)
        for number in range(1, 4):
            deliver(str(delivery))
            if number < 3:
                assert request(path).json()["status"] == "retry_wait"
                with database().begin() as conn:
                    assert claim(Store(conn), delivery) is None
                    conn.execute(
                        text("UPDATE outbox SET available_at=now() WHERE id=:id"),
                        {"id": delivery},
                    )
    assert request(f"{path}/steps").json()[-1]["error_code"] == "temporary_failure"
    assert len(request(f"{path}/attempts").json()) == 4
    assert command(path, "cancel") == "cancelled"


def test_deadline_and_manual_compatibility() -> None:
    path = prepare(dispatch="background")
    delivery = pending(path)
    attempt = take(delivery)
    expire(attempt, timeout=True)
    deliver(str(delivery))
    assert request(f"{path}/steps").json()[0]["error_code"] == "step_timeout"
    assert command(path, "cancel") == "cancelled"
    manual = prepare()
    assert command(manual, "execute") == "succeeded"
    assert not request(f"{manual}/attempts").json()
    assert not request(f"{manual}/inbox").json()


@pytest.mark.parametrize("partial", [False, True])
def test_permanent_source_error(partial: bool) -> None:
    path = prepare(dispatch="background", partial=partial, unavailable="calendar")
    for _ in range(9):
        deliver(str(pending(path)))
    assert request(path).json()["status"] == ("partial" if partial else "failed")
    assert len(request(f"{path}/attempts").json()) == 9
    assert len(request(f"{path}/inbox").json()) == int(partial)
