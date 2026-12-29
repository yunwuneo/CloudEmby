# syntax=docker/dockerfile:1

# ── Stage 1: Build React Web Console (/console) ───────────────────────────────
FROM node:22-alpine AS web-builder

WORKDIR /app/web

COPY web/package.json web/package-lock.json ./
RUN npm ci

COPY web/ ./
RUN npm run build


# ── Stage 2: Python 3.12 Runtime + FastAPI Backend ────────────────────────────
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH" \
    CLOUDEMBY_HOST=0.0.0.0 \
    CLOUDEMBY_PORT=8096 \
    CLOUDEMBY_DATA_DIR=/data \
    CLOUDEMBY_DATABASE_URL=sqlite+aiosqlite:////data/cloudemby.db \
    CLOUDEMBY_WEB_DIST_DIR=/app/web/dist \
    CLOUDEMBY_MOCK_MEDIA_DIR=/app/assets/mock-media \
    CLOUDEMBY_ALEMBIC_INI=/app/alembic.ini

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src/ ./src/
COPY assets/ ./assets/
COPY alembic.ini ./
COPY alembic/ ./alembic/
COPY config.example.yaml ./
RUN uv sync --frozen --no-dev

COPY --from=web-builder /app/web/dist ./web/dist

RUN groupadd --gid 1000 cloudemby \
    && useradd --uid 1000 --gid 1000 --create-home --home-dir /home/cloudemby --shell /usr/sbin/nologin cloudemby \
    && mkdir -p /data \
    && chown -R cloudemby:cloudemby /data /app

USER cloudemby

VOLUME ["/data"]
EXPOSE 8096

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["/app/.venv/bin/python", "-c", "import sys, urllib.request; resp = urllib.request.urlopen('http://127.0.0.1:8096/health', timeout=4); sys.exit(0 if resp.status == 200 else 1)"]

CMD ["/app/.venv/bin/uvicorn", "cloudemby.main:app", "--host", "0.0.0.0", "--port", "8096"]
