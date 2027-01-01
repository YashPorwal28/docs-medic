# One image for the api and tools services. Build from the repository root:
#   docker build -f backend/Dockerfile .
FROM ghcr.io/astral-sh/uv:0.13-python3.12-trixie-slim AS build
WORKDIR /app
ENV UV_PROJECT_ENVIRONMENT=/app/.venv UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12-slim
COPY --from=build /app/.venv /app/.venv
COPY benchmark /app/benchmark
ENV PATH=/app/.venv/bin:$PATH BENCHMARK_DIR=/app/benchmark API_HOST=0.0.0.0 TOOLS_HOST=0.0.0.0 \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
USER 10001:10001
EXPOSE 8102 8200
# The tools service runs the same image with: python -m docs_medic.tools_server
CMD ["python", "-m", "docs_medic.api"]
