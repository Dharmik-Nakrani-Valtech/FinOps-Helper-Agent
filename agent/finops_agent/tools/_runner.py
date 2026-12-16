"""Shared BigQuery execution: parameterized query, byte cap, audit log, errors-as-values."""

from __future__ import annotations

import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from google.api_core.exceptions import Forbidden, GoogleAPICallError, NotFound
from google.cloud import bigquery

from ..audit import log_tool_call, mask_text
from ..config import Settings
from ..models import ToolError

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"

_client_override: Any = None


def set_client(client: Any) -> None:
    """Inject a client (tests). Pass None to reset."""
    global _client_override
    _client_override = client
    _real_client.cache_clear()


@lru_cache(maxsize=4)
def _real_client(project: str, sa_email: str) -> bigquery.Client:
    from ..auth import get_impersonated_credentials

    creds = get_impersonated_credentials(sa_email)
    return bigquery.Client(project=project, credentials=creds)


def explain_bigquery_error(exc: GoogleAPICallError, settings: Settings) -> ToolError:
    """A specific, safe explanation of a failed BigQuery call, so the user (and the model) can say what to fix.

    Only the first line of Google's reason is included, with project IDs masked.
    """
    lines = str(getattr(exc, "message", "") or exc).strip().splitlines()
    reason = mask_text(lines[0])[:240] if lines else type(exc).__name__
    text = str(exc).lower()
    cap_gib = settings.max_bytes_billed / 1024**3
    if isinstance(exc, NotFound):
        code, message = (
            "BIGQUERY_NOT_FOUND",
            "The billing export table or dataset was not found. Check the billing table name (Connection tab or "
            "the deployment's configured table) and that the export has already created the table.",
        )
    elif isinstance(exc, Forbidden):
        code, message = (
            "BIGQUERY_FORBIDDEN",
            "The read-only service account may not read the billing table. It needs bigquery.dataViewer on the export "
            "dataset and bigquery.jobUser on the project; an administrator can grant them (the deploy does this for "
            "the dataset it is told about).",
        )
    elif "bytes billed" in text:
        code, message = (
            "BYTE_CAP_EXCEEDED",
            f"The query would scan more data than the safety cap of {cap_gib:g} GiB allows. Use a shorter date range, "
            "or ask an administrator to raise the cap (deploy option -MaxBytesBilledGiB).",
        )
    elif "_partitiontime" in text or ("unrecognized name" in text and "partition" in text):
        code, message = (
            "PARTITION_MODE_MISMATCH",
            "The billing table is not partitioned by ingestion time, which this deployment assumes. Ask an "
            "administrator to deploy with -PartitionMode usage_start_time.",
        )
    else:
        code, message = (
            "BIGQUERY_ERROR",
            "The BigQuery query failed. Try a shorter time range or check the billing table and permissions.",
        )
    return ToolError(error_code=code, message=f"{message} Google says: {reason}")


def get_client(settings: Settings) -> Any:
    """BigQuery client for this project's read-only account (a test client when one is set)."""
    if _client_override is not None:
        return _client_override
    return _real_client(settings.customer_project_id, settings.customer_sa_email)


def load_template(name: str) -> str:
    """Read a fixed SQL template by name."""
    return (SQL_DIR / f"{name}.sql").read_text(encoding="utf-8")


def partition_filter(settings: Settings, start_param: str) -> str:
    """Partition-pruning predicate. Only fixed text plus a parameter name; values stay query parameters.

    Ingestion-time partitioned exports are pruned via _PARTITIONTIME. Rows land on or after their usage day,
    so one day of margin before the start is enough; NULL covers rows still in the streaming buffer.
    Field-partitioned exports prune on usage_start_time, which every template already filters on.
    """
    if settings.partition_mode == "ingestion":
        return f"AND (_PARTITIONTIME >= TIMESTAMP_SUB(@{start_param}, INTERVAL 1 DAY) OR _PARTITIONTIME IS NULL)"
    return ""


def render_sql(
    template: str, settings: Settings, start_param: str, group_expr: str = "", filter_expr: str = ""
) -> str:
    """Fill the only placeholders SQL templates may have: validated table, fixed group and filter expressions
    (constants chosen in code, never user input; the filtered value is always a query parameter), partition filter."""
    return (
        load_template(template)
        .replace("{table}", settings.billing_table)
        .replace("{group_expr}", group_expr)
        .replace("{filter_expr}", filter_expr)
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
    """Run a parameterised query with the byte cap; returns the rows and bytes billed, or a ToolError."""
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
        return explain_bigquery_error(exc, settings)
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
