#!/usr/bin/env bash
# Day-to-day commands for FinOps Helper (macOS, Linux, WSL, Cloud Shell).
#
#   scripts/run.sh local              run the web app locally (creates .venv, migrates, starts the dev server)
#   scripts/run.sh check              the project checks: ruff, ruff format --check, mypy, pytest
#   scripts/run.sh proxy  --project-id ID [--region R]    open the private Cloud Run app on http://localhost:8080
#   scripts/run.sh logs   --project-id ID [--region R]    last 50 Cloud Run log lines
#   scripts/run.sh notify [--send]                        findings notification (dry run unless --send), run locally
#
# Nothing here creates keys or prints secrets. Local runs use your own `gcloud auth application-default login`.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
VENV="$REPO_ROOT/.venv"
SERVICE_NAME="finops-helper"

usage() {
  cat <<'EOF'
Usage: scripts/run.sh <command> [options]

Commands
  local   [--port N] [--skip-install] [--no-migrate]
  check
  proxy   --project-id ID [--region REGION]      (default region europe-west1; port 8080 is required by the CSRF allow-list)
  logs    --project-id ID [--region REGION] [--limit N]
  notify  [--send]
Environment: PYTHON (interpreter used to create the .venv; default: python3.12, then python3).
EOF
}

die() { printf 'ERROR: %s\n' "$1" >&2; exit 1; }
note() { printf '  %s\n' "$1"; }

# Python 3.12 is required (CLAUDE.md); say so instead of failing later with a syntax error.
find_python() {
  local candidate
  for candidate in "${PYTHON:-}" python3.12 python3; do
    [[ -n "$candidate" ]] || continue
    command -v "$candidate" >/dev/null 2>&1 || continue
    if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3, 12) else 1)' 2>/dev/null; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

ensure_venv() {
  local install="$1" py
  if [[ ! -x "$VENV/bin/python" ]]; then
    py="$(find_python)" || die "Python 3.12 or newer was not found. Install it, or set PYTHON=/path/to/python3.12."
    note "Creating $VENV with $py"
    "$py" -m venv "$VENV"
    install=1
  fi
  if [[ "$install" == 1 ]]; then
    note "Installing the project and its dev tools (pip install -e .[dev])"
    "$VENV/bin/python" -m pip install --quiet --upgrade pip
    "$VENV/bin/python" -m pip install --quiet -e "$REPO_ROOT[dev]"
  fi
}

need_value() { [[ $# -ge 2 && -n "${2:-}" ]] || die "$1 needs a value (see --help)."; }

cmd_local() {
  local port=8000 install=0 migrate=1
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --port) need_value "$@"; port="$2"; shift 2 ;;
      --skip-install) install=-1; shift ;;
      --no-migrate) migrate=0; shift ;;
      *) die "Unknown option for local: $1" ;;
    esac
  done
  [[ "$port" =~ ^[0-9]+$ && "$port" -ge 1 && "$port" -le 65535 ]] || die "--port must be 1 to 65535."
  if [[ "$install" == -1 ]]; then
    [[ -x "$VENV/bin/python" ]] || die "--skip-install needs an existing .venv (run once without it)."
    install=0
  else
    install=1
  fi
  ensure_venv "$install"
  command -v gcloud >/dev/null 2>&1 || printf 'WARNING: gcloud was not found; connecting a project needs "gcloud auth application-default login".\n' >&2

  export DJANGO_DEBUG=1
  export PYTHONPATH="$REPO_ROOT/agent${PYTHONPATH:+:$PYTHONPATH}"
  cd "$REPO_ROOT/web"
  if [[ "$migrate" == 1 ]]; then
    "$VENV/bin/python" manage.py migrate
  fi
  if ! "$VENV/bin/python" manage.py shell -c 'import sys; from django.contrib.auth import get_user_model; sys.exit(0 if get_user_model().objects.exists() else 1)' >/dev/null 2>&1; then
    printf '\nNo user exists yet. Create one for the login page (it asks for a password; nothing is stored in the repo):\n'
    "$VENV/bin/python" manage.py createsuperuser
  fi
  printf '\nOpen http://127.0.0.1:%s, sign in, open the Connection tab and connect a project.\n' "$port"
  printf 'Needs: gcloud auth application-default login as a user who may impersonate the read-only service account, and Gemini access for the chat.\n\n'
  exec "$VENV/bin/python" manage.py runserver "127.0.0.1:$port"
}

cmd_check() {
  [[ $# -eq 0 ]] || die "check takes no options."
  ensure_venv 0
  cd "$REPO_ROOT"
  local failed=0 name
  run_check() {
    name="$1"; shift
    printf '\n== %s\n' "$name"
    if ! "$@"; then failed=1; printf 'FAILED: %s\n' "$name" >&2; fi
  }
  run_check "ruff check" "$VENV/bin/ruff" check .
  run_check "ruff format --check" "$VENV/bin/ruff" format --check .
  run_check "mypy" "$VENV/bin/mypy"
  run_check "pytest" "$VENV/bin/python" -m pytest
  if command -v terraform >/dev/null 2>&1; then
    run_check "terraform fmt -check" terraform fmt -check -recursive terraform
  else
    printf '\n(terraform not found: skipping terraform fmt -check)\n'
  fi
  [[ "$failed" == 0 ]] || die "One or more checks failed."
  printf '\nAll checks passed.\n'
}

# Shared --project-id / --region parsing for the Cloud Run commands.
parse_cloud_args() {
  PROJECT_ID=""; REGION="europe-west1"; LIMIT=50
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --project-id) need_value "$@"; PROJECT_ID="$2"; shift 2 ;;
      --region) need_value "$@"; REGION="$2"; shift 2 ;;
      --limit) need_value "$@"; LIMIT="$2"; shift 2 ;;
      *) die "Unknown option: $1" ;;
    esac
  done
  [[ -n "$PROJECT_ID" ]] || die "--project-id is required."
  [[ "$PROJECT_ID" =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]] || die "--project-id '$PROJECT_ID' is not a valid GCP project ID."
  [[ "$REGION" =~ ^[a-z]+-[a-z]+[0-9]$ ]] || die "--region '$REGION' is not a GCP region."
  [[ "$LIMIT" =~ ^[0-9]+$ && "$LIMIT" -ge 1 && "$LIMIT" -le 1000 ]] || die "--limit must be 1 to 1000."
  command -v gcloud >/dev/null 2>&1 || die "'gcloud' was not found on PATH."
}

cmd_proxy() {
  parse_cloud_args "$@"
  printf 'Proxying %s (%s) to http://localhost:8080. Keep this window open; stop with Ctrl+C.\n' "$SERVICE_NAME" "$REGION"
  printf 'Only accounts given with --invoker-member at deploy time can use it. Use http://localhost:8080 exactly.\n'
  exec gcloud run services proxy "$SERVICE_NAME" --region "$REGION" --project "$PROJECT_ID" --port 8080
}

cmd_logs() {
  parse_cloud_args "$@"
  exec gcloud run services logs read "$SERVICE_NAME" --region "$REGION" --project "$PROJECT_ID" --limit "$LIMIT"
}

cmd_notify() {
  ensure_venv 0
  export DJANGO_DEBUG=1
  export PYTHONPATH="$REPO_ROOT/agent${PYTHONPATH:+:$PYTHONPATH}"
  cd "$REPO_ROOT/web"
  exec "$VENV/bin/python" manage.py notify_findings "$@"
}

main() {
  local cmd="${1:-}"
  [[ $# -eq 0 ]] || shift
  case "$cmd" in
    local) cmd_local "$@" ;;
    check) cmd_check "$@" ;;
    proxy) cmd_proxy "$@" ;;
    logs) cmd_logs "$@" ;;
    notify) cmd_notify "$@" ;;
    -h | --help | help | "") usage ;;
    *) usage >&2; die "Unknown command: $cmd" ;;
  esac
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
