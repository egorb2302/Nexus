import os
import subprocess
from pathlib import Path
from uuid import uuid4


def main() -> None:
    if not Path("web/dist/index.html").is_file():
        raise SystemExit("Build the editor with npm --prefix web run build first")
    compose = [
        "docker",
        "compose",
        "-p",
        f"nexus-editor-{uuid4().hex[:12]}",
        "-f",
        "compose.yaml",
        "-f",
        "compose.editor.yaml",
        "-f",
        "scripts/daily.compose.yaml",
        "--profile",
        "api",
    ]
    try:
        subprocess.run([*compose, "up", "--build", "--wait", "api"], check=True, timeout=240)
        address = subprocess.check_output([*compose, "port", "api", "3730"], text=True).strip()
        host, port = address.rsplit(":", 1)
        if host != "127.0.0.1" or not port.isdecimal():
            raise SystemExit("The test API must be on loopback")
        env = {**os.environ, "NEXUS_TEST_PORT": port}
        subprocess.run(["node", "web/tests/roundtrip.mjs"], env=env, check=True, timeout=90)
        subprocess.run(
            ["node", "node_modules/@playwright/test/cli.js", "test"],
            cwd="web",
            env=env,
            check=True,
            timeout=300,
        )
    finally:
        subprocess.run([*compose, "down", "-v", "--rmi", "local"], check=True, timeout=90)


if __name__ == "__main__":
    main()
