"""Audit logging for every tool call. Project IDs are masked."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from .config import PROJECT_ID_RE

logger = logging.getLogger("finops.audit")
# Google service names look like project IDs inside permission names (bigquery.tables.getData); never mask those.
_SERVICE_PREFIXES = (
    "bigquery|compute|storage|iam|run|secretmanager|artifactregistry|cloudasset|monitoring|recommender|"
    "aiplatform|serviceusage|resourcemanager|logging|cloudbuild|cloudkms|pubsub|container|sqladmin|google"
)
_TABLE_PROJECT_RE = re.compile(
    # (?<!\.): a project ID is never the second or later part of a dotted name (google.cloudsql.instance.X)
    rf"(?<!\.)\b(?!(?:{_SERVICE_PREFIXES})\.)[a-z][a-z0-9-]{{4,28}}[a-z0-9]"
    r"(?=\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+|:[A-Za-z0-9_]+\.[A-Za-z0-9_]+)"
)


# Standard export tables are named gcp_billing_export_v1_<BILLING_ACCOUNT_ID>; the suffix is a billing ID.
_BILLING_TABLE_RE = re.compile(r"(gcp_billing_export_(?:resource_)?v\d_)[A-Za-z0-9_]+")


def mask_project_id(value: str) -> str:
    """Keep the first and last two characters so log lines stay traceable without naming the project."""
    if len(value) <= 4:
        return "***"
    return f"{value[:2]}***{value[-2:]}"


def mask_text(value: str) -> str:
    """Mask project IDs inside <project>.<dataset>.<table> references and billing account IDs in export table names."""
    masked = _TABLE_PROJECT_RE.sub(lambda m: mask_project_id(m.group(0)), value)
    return _BILLING_TABLE_RE.sub(r"\1***", masked)


# Only these parameters can carry a project ID as a whole value; other strings (e.g. group_by) are left readable.
_PROJECT_KEYS = {"project", "project_id"}


def mask_value(value: Any) -> Any:
    """Mask a value that may be a whole project ID or text that contains table references."""
    if isinstance(value, str):
        if PROJECT_ID_RE.match(value):
            return mask_project_id(value)
        return mask_text(value)
    return value


def log_tool_call(
    *,
    tool: str,
    params: dict[str, Any],
    status: str,
    row_count: int = 0,
    bytes_billed: int = 0,
    latency_ms: float = 0.0,
    error: str | None = None,
) -> None:
    """Write one JSON audit line per tool call, with project IDs masked."""
    record: dict[str, Any] = {
        "tool": tool,
        "params": {
            k: (mask_value(v) if k in _PROJECT_KEYS else mask_text(v) if isinstance(v, str) else v)
            for k, v in params.items()
        },
        "status": status,
        "row_count": row_count,
        "bytes_billed": bytes_billed,
        "latency_ms": round(latency_ms, 1),
    }
    if error:
        record["error"] = mask_text(error)
    logger.info(json.dumps(record, default=str))
