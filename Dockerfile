FROM python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS base
WORKDIR /app

FROM base AS dependencies
COPY --from=ghcr.io/astral-sh/uv:0.12.17@sha256:10787c682e4184e4f290de1171fd4703dc63de99221f10fe1c99002ce7fa9acc /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-build --no-cache

FROM base AS api
RUN groupadd --gid 10001 nexus && useradd --uid 10001 --gid nexus --no-create-home nexus
COPY --from=dependencies /app/.venv .venv
COPY alembic.ini ./
COPY migrations/ migrations/
COPY nexus/ nexus/
USER 10001:10001
ENTRYPOINT [".venv/bin/python", "-B", "-m", "nexus.server"]

FROM base AS demo
COPY nexus/ nexus/
USER 10001:10001
ENTRYPOINT ["python", "-B", "-m", "nexus"]
