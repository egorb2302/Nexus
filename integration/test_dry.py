from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from nexus.database import StorageError, database
from nexus.demo import WEEK_ID
from nexus.execution import Execution
from nexus.revisions import digest
from nexus.sources import Sources
from nexus.storage import Store

from .test_execution import command, prepare, request
from .test_sources import connect, publish, start


def test_preview_and_local_replay_keep_the_published_inputs() -> None:
    version = request(prepare()).json()["workflow_version_id"]
    original = request(
        f"versions/{version}/runs",
        {
            "idempotency_key": "local",
            "mode": "local",
            "input_refs": [{"dataset": WEEK_ID, "day": "2026-01-07"}],
            "trigger": {"timezone": "UTC", "local_time": "12:45"},
        },
        202,
    ).json()["run_id"]
    original_path = f"runs/{original}"
    assert command(original_path, "execute") == "succeeded"
    saved = request(f"{original_path}/inbox").json()
    assert len(saved) == 1
    before = request(original_path).json()
    assert before["dry_run"] is False
    workflow = request(f"versions/{version}").json()["workflow_id"]
    request(
        f"workflows/{workflow}/publish",
        {"expected_revision": 1, "idempotency_key": "second"},
        201,
    )
    with database().begin() as conn:
        store = Store(conn)
        preview = store.preview(UUID(version))["run_id"]
        replay = store.replay(UUID(original))["run_id"]
        assert preview != replay != UUID(original)
        for run in (preview, replay):
            assert not conn.scalar(
                text("SELECT EXISTS(SELECT FROM outbox WHERE run_id=:run)"), {"run": run}
            )
        with pytest.raises(StorageError) as error:
            Store(conn, uuid4()).replay(UUID(original))
        assert error.value.status == 404
    for run in (preview, replay):
        path = f"runs/{run}"
        data = request(path).json()
        assert data["dry_run"] and data["dispatch"] == "manual"
        assert data["workflow_version_id"] == version
        assert data["replay_of"] == (original if run == replay else None)
        assert digest(data["snapshot"]) == data["input_digest"]
        assert data["snapshot"]["model"]["simulated"]
        assert "local_inbox" not in data["snapshot"]
        assert command(path, "execute") == "succeeded"
        assert request(f"{path}/inbox").json() == []
    after = request(f"runs/{replay}").json()
    expected = before["snapshot"].copy()
    del expected["local_inbox"]
    assert after["snapshot"] == {**expected, "replay_of": original}
    assert request(original_path).json() == before
    assert request(f"{original_path}/inbox").json() == saved


def test_replay_preserves_faults_and_links_the_immediate_parent() -> None:
    path = prepare(partial=True, unavailable="calendar")
    run = request(path).json()
    with database().begin() as conn:
        store = Store(conn)
        old = UUID(run["run_id"])
        version = UUID(run["workflow_version_id"])
        first = store.preview(version, old)["run_id"]
        second = store.replay(first)["run_id"]
        assert store.run(second)["replay_of"] == first
        with pytest.raises(StorageError) as error:
            store.preview(uuid4(), old)
        assert error.value.code == "replay_unavailable"
    assert command(f"runs/{second}", "execute") == "partial"
    assert request(path).json() == run


def test_connected_and_revoked_inputs_are_never_replayed(files: dict[str, str]) -> None:
    notes = connect("notes", "note")
    path = publish(notes, connect("calendar", "events"))
    run = UUID(start(path).split("/")[1])
    files.clear()
    with database().begin() as conn:
        store = Store(conn)
        with pytest.raises(StorageError) as error:
            store.preview(UUID(path.split("/")[1]))
        assert error.value.code == "preview_unavailable"
        with pytest.raises(StorageError) as error:
            store.replay(run)
        assert error.value.code == "replay_unavailable"
        Sources(store).revoke(UUID(notes))
        with pytest.raises(StorageError) as error:
            store.replay(run)
        assert error.value.code == "source_denied"
    workflow = request(path.removesuffix("/runs")).json()["workflow_id"]
    assert request(f"workflows/{workflow}/runs").json() == []


def test_live_profile_cannot_be_replayed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_OLLAMA_MODEL", "fixture")
    monkeypatch.setenv("NEXUS_QUEUE", "1")
    version = request(prepare()).json()["workflow_version_id"]
    receipt = request(
        f"versions/{version}/runs",
        {
            "mode": "dry_run",
            "dispatch": "background",
            "model": {"profile": "live"},
            "input_refs": [{"dataset": WEEK_ID, "day": "2026-01-06"}],
            "idempotency_key": "live-fixture",
        },
        202,
    ).json()
    with database().begin() as conn:
        store = Store(conn)
        run = UUID(receipt["run_id"])
        with pytest.raises(StorageError) as error:
            store.replay(run)
        assert error.value.code == "replay_unavailable"
        Execution(store, run).cancel()
