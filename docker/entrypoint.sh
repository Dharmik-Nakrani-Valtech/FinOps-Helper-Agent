#!/bin/sh
set -eu

python web/manage.py migrate --noinput

# Create or refresh the first user from DJANGO_SUPERUSER_* (password from Secret Manager, never baked in).
# The command uses a deterministic password salt so sessions stay valid across restarts and instances.
python web/manage.py bootstrap_admin

cd web
exec gunicorn config.wsgi:application \
  --bind "0.0.0.0:${PORT:-8080}" \
  --workers 2 --threads 4 --timeout 120 \
  --access-logfile -
