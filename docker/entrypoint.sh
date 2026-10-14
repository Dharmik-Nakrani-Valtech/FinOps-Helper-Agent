#!/bin/sh
set -eu

python web/manage.py migrate --noinput

# PoC bootstrap: create the first user if DJANGO_SUPERUSER_* are provided (password from Secret Manager, never baked in).
if [ -n "${DJANGO_SUPERUSER_USERNAME:-}" ] && [ -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]; then
  python web/manage.py createsuperuser --noinput --email "${DJANGO_SUPERUSER_EMAIL:-admin@example.invalid}" || true
fi

cd web
exec gunicorn config.wsgi:application \
  --bind "0.0.0.0:${PORT:-8080}" \
  --workers 2 --threads 4 --timeout 120 \
  --access-logfile -
