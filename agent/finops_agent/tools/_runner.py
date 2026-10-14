"""Shared BigQuery execution: parameterized query, byte cap, audit log, errors-as-values."""

from __future__ import annotations

import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from google.api_core.exceptions import GoogleAPICallError
from google.cloud import bigquery

from ..audit import log_tool_call
from ..config import Settings
from ..models import ToolError

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"

_client_override: Any = None


def set_client(client: Any) -> None:
    """Inject a client (tests, fake backend). Pass None to reset."""
    global _client_override
    _client_override = client
    _real_client.cache_clear()


@lru_cache(maxsize=4)
def _real_client(project: str, sa_email: str) -> bigquery.Client:
    from ..auth import get_impersonated_credentials

    creds = get_impersonated_credentials(sa_email)
    return bigquery.Client(project=project, credentials=creds)


def get_client(settings: Settings) -> Any:
    if _client_override is not None:
        return _client_override
    if settings.backend == "fake":
        from ..fake_backend import FakeBigQueryClient

        return FakeBigQueryClient()
    return _real_client(settings.customer_project_id, settings.customer_sa_email)


def load_template(name: str) -> str:
    return (SQL_DIR / f"{name}.sql").read_text(encoding="utf-8")


def partition_filter(settings: Settings, start_param: str) -> str:
    """Partition-pruning predicate. Only fixed text plus a parameter name; values stay query parameters.

    Ingestion-time partitioned exports are pruned via _PARTITIONTIME (rows land on or after their usage day,
    so one day of margin before the start is enough; NULL covers rows still in the streaming buffer). Field-partitioned exports prune on usage_start_time,
    which every template already filters on.
    """
    if settings.partition_mode == "ingestion":
        return f"AND (_PARTITIONTIME >= TIMESTAMP_SUB(@{start_param}, INTERVAL 1 DAY) OR _PARTITIONTIME IS NULL)"
    return ""


def render_sql(template: str, settings: Settings, start_param: str, group_expr: str = "") -> str:
    """Fill the only placeholders SQL templates may have: validated table, fixed group expression, partition filter."""
    return (
        load_template(template)
        .replace("{table}", settings.billing_table)
        .replace("{group_expr}", group_expr)
        .replace("{partition_filter}", partition_filter(settings, start_param))
    )


def run_query(
    *,
    tool: str,
    settings: Settings,
    sql: str,
    params: list[bigquery.ScalarQueryParameter],
    audit_params: dict[str, Any],
) -> tuple[list[Any], int] | ToolError:
    start = time.perf_counter()
    try:
        client = get_client(settings)
        job_config = bigquery.QueryJobConfig(
            query_parameters=params,
            maximum_bytes_billed=settings.max_bytes_billed,
            use_legacy_sql=False,
        )
        job = client.query(sql, job_config=job_config)
        rows = list(job.result())
        billed = int(job.total_bytes_billed or 0)
    except GoogleAPICallError as exc:
        latency = (time.perf_counter() - start) * 1000
        log_tool_call(tool=tool, params=audit_params, status="error", latency_ms=latency, error=str(exc))
        return ToolError(
            error_code="BIGQUERY_ERROR",
            message="The BigQuery query failed (permissions, missing table, or the byte cap was exceeded). "
            "Try a shorter time range or check onboarding.",
        )
    except Exception as exc:  # auth/impersonation failures etc.; never leak details to the model
        latency = (time.perf_counter() - start) * 1000
        log_tool_call(tool=tool, params=audit_params, status="error", latency_ms=latency, error=type(exc).__name__)
        return ToolError(error_code="BACKEND_UNAVAILABLE", message="Could not reach the billing backend.")
    latency = (time.perf_counter() - start) * 1000
    log_tool_call(
        tool=tool,
        params=audit_params,
        status="ok",
        row_count=len(rows),
        bytes_billed=billed,
        latency_ms=latency,
    )
    return rows, billed
