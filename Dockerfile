# syntax=docker/dockerfile:1
FROM python:3.14-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-editable

FROM python:3.14-slim
# The running service installs nothing: no pip, and none of the packaging code bundled with it
RUN pip uninstall -y pip && rm -rf /usr/local/lib/python3.14/ensurepip \
    && useradd --system --uid 10001 --no-create-home agent
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY ui ./ui
COPY aidashboard ./aidashboard
COPY agents ./agents
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 LANGGRAPH_STRICT_MSGPACK=true
USER 10001
EXPOSE 8000
# One process per container; more capacity is more containers (ADR-0006). 20 s to finish requests on stop.
CMD ["uvicorn", "agent_platform.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--no-server-header", "--no-access-log", "--timeout-graceful-shutdown", "20"]
