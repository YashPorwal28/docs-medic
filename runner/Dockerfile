FROM ghcr.io/astral-sh/uv:0.13-python3.12-trixie-slim AS build
WORKDIR /app
ENV UV_PROJECT_ENVIRONMENT=/app/.venv UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# Runs as root only because the mounted Docker socket is owned by root. Run it with
# all capabilities dropped, a read-only root and no-new-privileges.
FROM python:3.12-slim
COPY --from=build /app/.venv /app/.venv
EXPOSE 8300
HEALTHCHECK --interval=10s --timeout=3s CMD ["/app/.venv/bin/python", "-c", "import os,urllib.request as u; u.urlopen(f'http://127.0.0.1:{os.environ.get(\"RUNNER_PORT\",\"8300\")}/healthz', timeout=2)"]
CMD ["/app/.venv/bin/python", "-m", "medic_runner"]
