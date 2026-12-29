FROM python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0
WORKDIR /app
COPY nexus/ nexus/
USER 10001:10001
ENTRYPOINT ["python", "-B", "-m", "nexus"]
