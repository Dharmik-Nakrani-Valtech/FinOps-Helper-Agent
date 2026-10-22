"""Read-only connectivity check used by POST /api/onboard: impersonate, then dry-run a query."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Any

from google.api_core.exceptions import Forbidden, GoogleAPICallError, NotFound
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.cloud import bigquery

from .audit import log_tool_call
from .auth import get_impersonated_credentials
from .config import Settings
from .tools._runner import get_client, render_sql


def _reason(exc: Exception) -> str:
    """First line of Google's own error text (it names the missing permission or table), capped for the UI."""
    text = str(getattr(exc, "message", "") or exc).strip().splitlines()
    return (text[0] if text else type(exc).__name__)[:300]


def check_connectivity(settings: Settings) -> dict[str, Any]:
    """Returns {"ok": bool, "step": str, "message": str, ...}. Never raises; never returns secrets."""
    start = time.perf_counter()
    params_for_log = {"project": settings.customer_project_id, "table": settings.billing_table}

    def done(ok: bool, step: str, message: str, **extra: Any) -> dict[str, Any]:
        log_tool_call(
            tool="onboard_check",
            params=params_for_log,
            status="ok" if ok else "error",
            latency_ms=(time.perf_counter() - start) * 1000,
            error=None if ok else f"{step}: {message}",
        )
        return {"ok": ok, "step": step, "message": message, **extra}

    try:  # step 1: impersonation (mints a short-lived token; nothing is stored)
        creds = get_impersonated_credentials(settings.customer_sa_email)
        creds.refresh(Request())  # type: ignore[no-untyped-call]
    except GoogleAuthError:
        return done(
            False,
            "impersonation",
            "Could not impersonate the service account. Check that the platform SA has tokenCreator on it.",
        )
    except Exception as exc:
        return done(False, "impersonation", f"Impersonation failed ({type(exc).__name__}).")

    try:  # step 2: dry-run (no bytes billed) against the billing export with a partition filter
        end = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        sql = render_sql("connectivity_check", settings, "start_ts")
        cfg = bigquery.QueryJobConfig(
            dry_run=True,
            use_query_cache=False,
            maximum_bytes_billed=settings.max_bytes_billed,
            query_parameters=[
                bigquery.ScalarQueryParameter("start_ts", "TIMESTAMP", end - timedelta(days=1)),
                bigquery.ScalarQueryParameter("end_ts", "TIMESTAMP", end),
            ],
        )
        job = get_client(settings).query(sql, job_config=cfg)
        scanned = int(job.total_bytes_processed or 0)
    except NotFound as exc:
        return done(
            False,
            "dry_run_query",
            "Table or dataset not found. Check the table name exactly, and that the billing export has created the "
            f"table yet (it can take hours after enabling). Google says: {_reason(exc)}",
        )
    except Forbidden as exc:
        return done(
            False,
            "dry_run_query",
            "Access denied. The read-only service account needs bigquery.dataViewer on the export dataset and "
            f"bigquery.jobUser on the project. Google says: {_reason(exc)}",
        )
    except GoogleAPICallError as exc:
        return done(False, "dry_run_query", f"Dry-run failed ({type(exc).__name__}). Google says: {_reason(exc)}")
    except Exception as exc:
        return done(False, "dry_run_query", f"Dry-run failed ({type(exc).__name__}).")
    return done(True, "dry_run_query", "Impersonation and dry-run query succeeded.", estimated_bytes_scanned=scanned)
