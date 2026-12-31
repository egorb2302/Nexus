from uuid import uuid4

from nexus.revisions import Document

from .test_execution import command, request
from .test_sources import connect
from .test_storage import publish


def install(bindings: dict[str, str] | None = None) -> Document:
    template = request("templates/standup").json()
    assert template["slots"] == [{"id": "n2", "kind": "notes", "required": False}]
    assert "sourceRef" not in str(template)
    draft = request(
        "templates/install",
        dict(
            idempotency_key=uuid4().hex,
            name="My standup",
            template=template,
            bindings=bindings or {},
        ),
        201,
    ).json()
    assert not request(f"workflows/{draft['id']}/versions").json()
    return publish(draft["id"], 1)


def test_standup_owner_review() -> None:
    version = install()
    key = {"idempotency_key": uuid4().hex}
    receipt = request(f"versions/{version['id']}/sample-inbox", key, 202).json()
    path = f"runs/{receipt['run_id']}"
    run = request(path).json()
    assert run["status"] == "succeeded"
    assert "meetings" not in run["snapshot"]
    assert request(f"{path}/usage").json()["totals"]["model_calls"] == 0
    (saved,) = request(f"{path}/inbox").json()
    inbox = f"inbox/{run['run_id']}/{saved['node_id']}"
    brief = request(inbox).json()["brief"]
    assert brief["events"] == []
    assert [task["status"] for task in brief["tasks"]] == ["done", "waiting", "open"]
    for task in brief["tasks"]:
        note = request(task["source_url"].removeprefix("/api/v1/")).json()
        assert task["title"] in str(note)
    approvals = f"{inbox}/approvals"
    assert request(approvals).json() == []
    proposal = {**key, "recipient": "team@example.test", "text": "Release checklist published"}
    request(approvals, {**proposal, "recipient": "team-a,team-b"}, 422)
    pending = request(approvals, proposal).json()
    assert pending["status"] == "pending" and pending["simulated_at"] is None
    review = f"approvals/{pending['id']}"
    confirmation = {**key, "payload_hash": pending["payload_hash"]}
    request(f"{review}/simulate", confirmation, 409)
    request(f"{review}/decision", {**confirmation, "decision": "approve"})
    assert request(f"{review}/simulate", confirmation).json()["status"] == "simulated"
    assert request(inbox).json()["brief"] == brief
    copy = request(f"{path}/replay", key, 202).json()
    assert request(f"runs/{copy['run_id']}/inbox").json() == []
    assert (
        request(f"versions/{version['id']}/template").json() == request("templates/standup").json()
    )


def test_standup_uses_only_bound_project(files: dict[str, str]) -> None:
    files["review.md"] = (
        "---\nstatus: waiting\nwaiting_since: 2026-01-03T10:00:00Z\n---\n"
        "# Plan: Verify onboarding\nInternal context"
    )
    source = connect("notes", "note")
    version = install({"n2": source})
    path = f"versions/{version['id']}"
    template = request(f"{path}/template").json()
    assert source not in str(template) and template["slots"][0]["required"]
    receipt = request(
        f"{path}/runs",
        dict(
            mode="local",
            input_refs=[{"dataset": "connected", "day": "2026-01-06"}],
            idempotency_key=uuid4().hex,
        ),
        202,
    ).json()
    run = f"runs/{receipt['run_id']}"
    assert command(run, "execute") == "succeeded"
    (saved,) = request(f"{run}/inbox").json()
    (task,) = saved["brief"]["tasks"]
    assert task["title"] == "Verify onboarding" and task["status"] == "open"
    assert "Internal context" not in str(saved)
    assert task["source_ref"]["source_id"] == source
    request(f"sources/{source}/revoke", {"idempotency_key": uuid4().hex})
    request(f"{run}/inbox", status=403)
