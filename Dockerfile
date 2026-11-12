# syntax=docker/dockerfile:1
# ocrrag API: uvicorn + one Litestar app, plugins discovered via entry points.
# One process, one worker (ADR-0073 §9): horizontal scaling = more containers.

FROM ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 AS uv

FROM python:3.12-slim@sha256:4840d514c583a4d3d8cad3940e68dee6f0f6f3635c12fcd0a3d74c21a5b93a54 AS builder
WORKDIR /app
COPY --from=uv /uv /uvx /usr/local/bin/

# Workspace manifests and sources; uv resolves, builds wheels and installs in one layer.
COPY pyproject.toml uv.lock ./
COPY packages ./packages
COPY services ./services
COPY apps/api ./apps/api
COPY apps/cli ./apps/cli
COPY apps/worker ./apps/worker
COPY configs ./configs
RUN uv sync --frozen --no-dev --all-packages --no-editable

FROM python:3.12-slim@sha256:4840d514c583a4d3d8cad3940e68dee6f0f6f3635c12fcd0a3d74c21a5b93a54
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"
WORKDIR /app
RUN groupadd --system ocrrag && useradd --system --gid ocrrag ocrrag \
    && mkdir -p /app/data \
    && chown -R ocrrag:ocrrag /app/data
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/configs ./configs
USER ocrrag
EXPOSE 8000
VOLUME ["/app/data"]
HEALTHCHECK --interval=30s --timeout=3s --start-period=60s --retries=5 \
  CMD ["python", "-c", "import urllib.request,sys; r=urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2); sys.exit(0 if r.status==200 else 1)"]
# The pipeline builds at startup without touching the model servers; if a model is
# unreachable, asks/ingests answer 503 (TransientError) until it is — /readyz only
# probes the store. Watch `docker compose logs api` after bring-up.
CMD ["ocrrag-api", "--spec", "/app/configs/pipeline/production.yaml", "--host", "0.0.0.0", "--port", "8000"]
