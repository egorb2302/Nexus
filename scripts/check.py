import argparse
import subprocess
import sys


def run(*command: str) -> None:
    subprocess.run(command, check=True)


def output(*command: str) -> str:
    return subprocess.check_output(command, text=True, timeout=60)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--compose", action="store_true")
    args = parser.parse_args()
    python = sys.executable
    run(python, "-m", "ruff", "format", "--check")
    run(python, "-m", "ruff", "check")
    run(python, "-m", "mypy", "nexus", "tests", "scripts", "migrations", "integration")
    run(python, "-m", "pytest")
    if args.compose:
        run(python, "-m", "pytest", "integration")
        run("docker", "compose", "--profile", "api", "config", "--quiet")
        run(
            "docker",
            "compose",
            "-f",
            "compose.yaml",
            "-f",
            "compose.queue.yaml",
            "--profile",
            "queue",
            "config",
            "--quiet",
        )
        run("docker", "compose", "build", "api")
        run("docker", "compose", "build", "demo")
        for at in ("2026-01-06T09:00Z", "2026-01-11T09:00Z"):
            flags = ("--at", at, "--json")
            local = output(python, "-m", "nexus", *flags)
            docker = output("docker", "compose", "run", "--rm", "-T", "demo", *flags)
            if local != docker:
                raise SystemExit(f"Compose output differs at {at}")
            print(f"Matching local and Compose JSON at {at}")
        run(python, "scripts/restart.py")
        run(python, "scripts/demo_sources.py")
        run(python, "scripts/demo_daily.py")
        run(python, "scripts/demo_schedule.py")
        run(python, "scripts/demo_knowledge.py")
        run(python, "scripts/demo_agent.py")


if __name__ == "__main__":
    main()
