import json
from uuid import UUID, uuid4

import pytest

from nexus.database import DEMO_SPACE, StorageError, database
from nexus.execution import Execution
from nexus.registry import catalog
from nexus.revisions import ConnectSource, Document, Publish, StartRun
from nexus.sources import Sources
from nexus.storage import Store
from nexus.templates import InstallTemplate, export_template, install_template

from .test_execution import command, request
from .test_sources import connect


def publish(draft: Document) -> str:
    result = request(
        f"workflows/{draft['id']}/publish",
        {"expected_revision": 1, "idempotency_key": "publish"},
        201,
    )
    return str(result.json()["id"])


def test_standup_preview_install_and_demo_run() -> None:
    template = request("templates/standup").json()
    assert request("templates/preview", {"template": template}).json() == template
    body = {"template": template, "idempotency_key": uuid4().hex, "name": "My standup"}
    draft = request("templates/install", body, 201).json()
    assert request("templates/install", body, 201).json() == draft
    request("templates/install", {**body, "name": "Changed"}, 409)
    assert request(f"workflows/{draft['id']}/versions").json() == []
    assert draft["layout"] == template["layout"]
    version = publish(draft)
    assert request(f"versions/{version}/template").json() == template
    receipt = request(
        f"versions/{version}/runs",
        {
            "idempotency_key": uuid4().hex,
            "mode": "dry_run",
            "input_refs": [{"dataset": "synthetic-2026-W02-v1", "day": "2026-01-06"}],
        },
        202,
    ).json()
    assert command(f"runs/{receipt['run_id']}", "execute") == "succeeded"


def test_rebind_connected_template_in_independent_workspace(files: dict[str, str]) -> None:
    author_source = connect("notes", "note")
    body = {
        "template": request("templates/standup").json(),
        "name": "AuthorOnly",
        "bindings": {"n2": author_source},
        "idempotency_key": uuid4().hex,
    }
    original = request("templates/install", body, 201).json()
    version = publish(original)
    exported = request(f"versions/{version}/template")
    for private in (
        author_source,
        original["id"],
        version,
        str(DEMO_SPACE),
        "AuthorOnly",
        "review.md",
        "Check the prototype",
        "sourceRef",
    ):
        assert private not in exported.text
    template = exported.json()
    assert template["slots"] == [{"id": "n2", "kind": "notes", "required": True}]
    assert request("templates/preview", {"template": template}).json() == template
    body.update(template=template, name="Recipient", idempotency_key=uuid4().hex)
    request("templates/install", {**body, "bindings": {}}, 422)
    request("templates/install", {**body, "bindings": {"n3": author_source}}, 422)
    calendar = connect("calendar", "events")
    request("templates/install", {**body, "bindings": {"n2": calendar}}, 403)
    with database().begin() as conn:
        recipient = Store(conn, uuid4())
        with pytest.raises(StorageError) as error:
            export_template(recipient, UUID(version))
        assert error.value.status == 404
        with pytest.raises(StorageError) as error, conn.begin_nested():
            install_template(recipient, InstallTemplate.model_validate(body))
        assert error.value.status == 404
        assert not recipient.workflows()
        files["review.md"] = files["review.md"].replace("Check the prototype", "Recipient only")
        local = Sources(recipient).connect(
            ConnectSource(kind="notes", files=["note"], idempotency_key=uuid4().hex)
        )
        body["bindings"] = {"n2": str(local["id"])}
        draft = install_template(recipient, InstallTemplate.model_validate(body))
        assert author_source not in json.dumps(draft)
        assert draft["id"] != original["id"]
        assert recipient.versions(UUID(draft["id"])) == []
        assert recipient.one(
            """SELECT (SELECT count(*) FROM runs WHERE workspace_id=:space) AS runs,
                      (SELECT count(*) FROM schedules WHERE workspace_id=:space) AS schedules"""
        ) == {"runs": 0, "schedules": 0}
        registry = catalog()
        publication = recipient.publish(
            UUID(draft["id"]), Publish(expected_revision=1, idempotency_key="publish"), registry
        )
        receipt = recipient.start(
            publication["id"],
            StartRun.model_validate(
                {
                    "idempotency_key": uuid4().hex,
                    "mode": "dry_run",
                    "input_refs": [{"dataset": "connected", "day": "2026-01-06"}],
                }
            ),
        )
        job = Execution(recipient, receipt["run_id"])
        for _ in draft["graph"]["nodes"]:
            job.advance(registry)
        assert job.state()["status"] == "succeeded"
        assert "Recipient only" in str(job.steps())
        assert author_source not in str(job.steps())


def test_install_revalidates_graph_and_grant(files: dict[str, str]) -> None:
    template = request("templates/standup").json()
    source = connect("notes", "note")
    body = {
        "template": template,
        "name": "Recipient",
        "idempotency_key": uuid4().hex,
        "bindings": {"n2": source},
    }
    request(f"sources/{source}/revoke", {"idempotency_key": uuid4().hex})
    request("templates/install", body, 403)
    template["graph"]["nodes"][1]["config"] = {"sourceRef": source}
    request("templates/preview", {"template": template}, 422)
    request("templates/install", body, 422)
