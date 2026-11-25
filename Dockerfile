# syntax=docker/dockerfile:1
# Small runtime image for the qqqbot paper-trading daemon (arm64 + amd64).

# ---- build: resolve the locked dependencies into a venv ----
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# ---- runtime: just Python + the venv, non-root ----
FROM python:3.13-slim
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin bot \
 && mkdir -p /data && chown bot /data
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    TZ=America/New_York
WORKDIR /data
USER bot
ENTRYPOINT ["python", "-m", "qqqbot"]
CMD ["daemon", "--config", "/data/config.toml"]
