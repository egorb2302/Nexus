import subprocess
from typing import Any
from uuid import uuid4

import httpx

CORPUS = {
    "deploy": "Kubernetes release checklist",
    "cluster": "K8s cluster configuration",
    "restore": "PostgreSQL backup rotation",
    "database": "Postgres query planner",
    "test": "QA automation",
    "testplan": "Testing browser navigation",
    "traces": "Observability tracing pipeline",
    "alerts": "Monitoring alert rules",
    "ui": "Interface layout",
    "copy": "Editorial calendar",
    "events": "Team meeting notes",
    "budget": "Quarterly spending limits",
}
JUDGMENTS = {
    "kubernetes": {"deploy", "cluster"},
    "postgres": {"restore", "database"},
    "qa": {"test", "testplan"},
    "monitoring": {"traces", "alerts"},
    "calendar": {"copy"},
    "spending": {"budget"},
}


def exercise(client: httpx.Client) -> None:
    def post(path: str, **body: object) -> Any:
        return client.post(path, json=body).raise_for_status().json()

    def create(kind: str, documents: list[dict[str, Any]]) -> str:
        row = post("collections", idempotency_key=uuid4().hex, name="Synthetic", kind=kind)
        path = f"collections/{row['id']}"
        post(
            f"{path}/replace", idempotency_key=uuid4().hex, expected_revision=0, documents=documents
        )
        return path

    path = create(
        "notes",
        [{"key": key, "title": "Project note", "body": value} for key, value in CORPUS.items()],
    )
    for mode in ("lexical", "hybrid"):
        scores = []
        for query, relevant in JUDGMENTS.items():
            hits = post(f"{path}/search", query=query, mode=mode, limit=5)
            found = {row["key"] for row in hits}
            scores.append(len(found & relevant) / len(relevant))
            for hit in hits:
                citation = hit["citation"]
                url = citation["url"].removeprefix("/api/v1/")
                assert url.startswith(path + "/citations/")
                assert client.get(url).raise_for_status().json()["excerpt"] == CORPUS[hit["key"]]
            print(mode, query, sorted(found), scores[-1])
        print(f"{mode} macro Recall@5: {sum(scores) / len(scores):.3f}")

    job = {
        "title": "Backend engineer",
        "company": "Example",
        "skills": ["Python", "PostgreSQL"],
        "body": "Maintain local data services",
    }
    jobs = create("vacancies", [{"key": "job", **job}, {"key": "copy", **job}])
    result = post(f"{jobs}/career-monitor", role="Engineer", skills=["Python"])
    assert result["duplicates"] == 1 and not result["sent"]
    (vacancy,) = result["vacancies"]
    assert vacancy["gaps"] == ["PostgreSQL"]
    print(vacancy["draft"], "Gaps:", vacancy["gaps"])
    post(f"{path}/documents/cluster/delete", idempotency_key=uuid4().hex, expected_revision=1)
    assert [row["key"] for row in post(f"{path}/search", query="k8s")] == ["deploy"]
    post(f"{jobs}/revoke", idempotency_key=uuid4().hex, expected_revision=1)
    url = vacancy["citation"]["url"].removeprefix("/api/v1/")
    assert client.get(url).status_code == 404
    print("Deletion and revocation verified")


def main() -> None:
    compose = [
        "docker",
        "compose",
        "-p",
        f"nexus-kb-{uuid4().hex[:12]}",
        "-f",
        "compose.yaml",
        "-f",
        "scripts/daily.compose.yaml",
        "--profile",
        "api",
    ]
    try:
        subprocess.run([*compose, "up", "--build", "--wait", "api"], check=True, timeout=300)
        address = subprocess.check_output([*compose, "port", "api", "3730"], text=True).strip()
        assert address.startswith("127.0.0.1:")
        with httpx.Client(
            base_url=f"http://{address}/api/v1/", trust_env=False, timeout=30
        ) as client:
            exercise(client)
    finally:
        subprocess.run([*compose, "down", "-v"], check=True, timeout=90)


if __name__ == "__main__":
    main()
