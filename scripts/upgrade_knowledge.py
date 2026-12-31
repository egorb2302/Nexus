import json
import subprocess

COMPOSE = ["docker", "compose", "-p", "nexus-personal", "-f", "compose.yaml", "--profile", "api"]
DB = [*COMPOSE, "exec", "-T", "db"]
CHECK = """SELECT version_num FROM alembic_version;
SELECT count(*), md5(coalesce(string_agg(to_jsonb(w)::text, '' ORDER BY id), ''))
FROM workflows w;
SELECT count(*) FROM runs;
SELECT count(*) FROM sources;"""


def output(*args: str) -> str:
    return subprocess.check_output(args, timeout=60, text=True).strip()


def snapshot() -> str:
    return output(*DB, "psql", "-U", "postgres", "-d", "nexus", "-At", "-c", CHECK)


def main() -> None:
    services = set(output(*COMPOSE, "ps", "--services", "--status", "running").splitlines())
    if "db" not in services or services - {"api", "db"}:
        raise SystemExit("Start the N13 database alone or with the API. Stop queue services.")
    container = output(*COMPOSE, "ps", "-q", "db")
    mounts = json.loads(output("docker", "inspect", "--format", "{{json .Mounts}}", container))
    if not any(
        m.get("Name") == "nexus-personal_data" and m["Destination"] == "/var/lib/postgresql"
        for m in mounts
    ):
        raise SystemExit("Expected the original personal data volume")
    volumes = output("docker", "volume", "ls", "--format", "{{.Name}}").splitlines()
    if "nexus-personal_vector_data" in volumes:
        raise SystemExit("Destination already exists. Refusing to overwrite it.")
    if not snapshot().startswith("0009\n"):
        raise SystemExit("Expected the N13 schema 0009")
    subprocess.run([*COMPOSE, "pull", "db"], check=True, timeout=300)
    if "api" in services:
        subprocess.run([*COMPOSE, "stop", "api"], check=True, timeout=90)
    before = snapshot()
    archive = subprocess.check_output(
        [*DB, "pg_dump", "-U", "postgres", "-Fc", "nexus"], timeout=180
    )
    if not archive.startswith(b"PGDMP"):
        raise SystemExit("Unexpected PostgreSQL archive")
    subprocess.run([*COMPOSE, "up", "--wait", "db"], check=True, timeout=120)
    subprocess.run(
        [
            *DB,
            "pg_restore",
            "-U",
            "postgres",
            "-d",
            "nexus",
            "--single-transaction",
            "--exit-on-error",
            "--no-owner",
        ],
        input=archive,
        check=True,
        timeout=180,
    )
    if snapshot() != before:
        raise SystemExit("Restore verification failed. Original data volume retained.")
    print("Schema, workflow content and run/source counts match. Original volume retained.")
    print("Start the N14 API to apply migration 0010.")


if __name__ == "__main__":
    main()
