FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENV UV_NO_CACHE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev && useradd --create-home app && mkdir /data && chown app /data
USER app
ENV LOADGUARD_DB=/data/loadguard.db PORT=8000
EXPOSE 8000
CMD ["sh", "-c", "exec /app/.venv/bin/uvicorn loadguard.api:app --host 0.0.0.0 --port $PORT --no-server-header"]
