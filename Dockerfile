# syntax=docker/dockerfile:1
FROM python:3.15-slim AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY pyproject.toml ./
COPY agent ./agent
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir '.[postgres]'

FROM python:3.15-slim AS runtime
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/agent:/app/web \
    DJANGO_SETTINGS_MODULE=config.settings \
    DJANGO_DB_PATH=/tmp/db.sqlite3 \
    HOME=/tmp
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home app
COPY --from=builder /opt/venv /opt/venv
WORKDIR /app
COPY agent ./agent
COPY web ./web
COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod 0555 /entrypoint.sh \
    && DJANGO_DEBUG=1 python web/manage.py collectstatic --noinput \
    && chown -R app:app /app
USER 10001
EXPOSE 8080
ENTRYPOINT ["/entrypoint.sh"]
