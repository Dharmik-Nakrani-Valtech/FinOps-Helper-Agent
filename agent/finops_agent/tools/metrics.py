"""Cloud Monitoring tool: resource utilization over recent complete days. Read-only; values come from the API."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from google.cloud import monitoring_v3

from ..audit import mask_text
from ..config import PROJECT_ID_RE, load_settings
from ..models import MetricResource, MetricsResult, TimeRange, ToolError
from ._api import call_api, get_monitoring_client

MAX_DAYS = 14
MAX_RESULTS = 50
PAGE_SIZE = 500


@dataclass(frozen=True)
class MetricSpec:
    """One supported metric: its Cloud Monitoring type, unit and a plain description."""

    metric_type: str  # fixed constant; never built from user input
    unit: str  # "fraction" (0.0 to 1.0, can exceed 1.0) or "bytes"
    description: str


# Metric types, kinds and units confirmed in docs.cloud.google.com/monitoring/api/metrics_gcp_* (2026-10-21).
# Resource label names are NOT confirmed (VERIFY V23), so series are keyed by whichever known label is present.
METRICS = {
    "vm_cpu": MetricSpec("compute.googleapis.com/instance/cpu/utilization", "fraction", "Compute Engine VM CPU"),
    "cloudsql_cpu": MetricSpec("cloudsql.googleapis.com/database/cpu/utilization", "fraction", "Cloud SQL CPU"),
    "bucket_size": MetricSpec("storage.googleapis.com/storage/total_bytes", "bytes", "Cloud Storage bucket size"),
}
NAME_LABELS = ("instance_name", "database_id", "bucket_name")
ORDERS = ("highest_first", "lowest_first")  # which resources survive the limit when there are more than limit


def _err(code: str, message: str) -> dict[str, Any]:
    return ToolError(error_code=code, message=message).model_dump(mode="json")


def _series_name(labels: dict[str, str]) -> str:
    for key in NAME_LABELS:
        if labels.get(key):
            return labels[key]
    return ",".join(f"{k}={v}" for k, v in sorted(labels.items())) or "(unknown)"


def _query(
    client: Any, project: str, spec: MetricSpec, start: datetime, end: datetime, aligner: Any
) -> dict[str, tuple[dict[str, str], list[float]]]:
    """One day-aligned query; returns {series name: (labels, per-day values)} with same-name series merged."""
    request = monitoring_v3.ListTimeSeriesRequest(
        name=f"projects/{project}",
        filter=f'metric.type = "{spec.metric_type}"',
        interval=monitoring_v3.TimeInterval(start_time=start, end_time=end),
        aggregation=monitoring_v3.Aggregation(alignment_period=timedelta(days=1), per_series_aligner=aligner),
        view=monitoring_v3.ListTimeSeriesRequest.TimeSeriesView.FULL,
        page_size=PAGE_SIZE,
    )
    out: dict[str, tuple[dict[str, str], list[float]]] = {}
    for series in client.list_time_series(request=request):
        labels = {**dict(series.resource.labels), **dict(series.metric.labels)}
        name = _series_name(labels)
        values = [float(p.value.double_value) for p in series.points]
        if name in out:
            # Several series for one resource (for example one per storage class): sizes add up per bucket.
            prev_labels, prev = out[name]
            merged = [a + b for a, b in zip(prev, values, strict=False)] + prev[len(values) :] + values[len(prev) :]
            out[name] = (prev_labels, merged)
        else:
            out[name] = (labels, values)
    return out


def get_resource_metrics(
    metric: str, days: int = 7, limit: int = 20, order: str = "highest_first"
) -> dict[str, Any]:
    """Utilization of resources from Cloud Monitoring over the last complete days (UTC).

    Args:
        metric: One of "vm_cpu" (Compute Engine VM CPU utilization), "cloudsql_cpu" (Cloud SQL CPU
            utilization), "bucket_size" (Cloud Storage bucket size in bytes).
        days: 1 to 14 complete days ending at the start of today (UTC).
        limit: 1 to 50 resources.
        order: "highest_first" (default; the busiest resources) or "lowest_first" (the least used, which is
            what to ask for when looking for idle resources). Results are sorted by average in that order, and
            when there are more than `limit` resources the other end is cut off (truncated is true).

    Returns per resource the average of the daily means and the highest daily maximum. CPU values are
    fractions of 1.0 (1.0 = 100%, can exceed it); bucket_size is in bytes.
    """
    settings = load_settings()
    project = settings.customer_project_id
    spec = METRICS.get(metric)
    if spec is None:
        return _err("INVALID_PARAM", f"metric must be one of {sorted(METRICS)}")
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_DAYS:
        return _err("INVALID_PARAM", f"days must be an integer between 1 and {MAX_DAYS}")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_RESULTS:
        return _err("INVALID_PARAM", f"limit must be an integer between 1 and {MAX_RESULTS}")
    if order not in ORDERS:
        return _err("INVALID_PARAM", f"order must be one of {list(ORDERS)}")
    if not PROJECT_ID_RE.match(project):
        return _err("INVALID_PARAM", "project is not a valid project ID")

    end = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=days)
    client = get_monitoring_client(settings)

    def run() -> list[MetricResource]:
        means = _query(client, project, spec, start, end, monitoring_v3.Aggregation.Aligner.ALIGN_MEAN)
        peaks = _query(client, project, spec, start, end, monitoring_v3.Aggregation.Aligner.ALIGN_MAX)
        rows = []
        for name, (labels, daily) in means.items():
            if not daily:
                continue
            peak_days = peaks.get(name, (labels, daily))[1]
            rows.append(
                MetricResource(
                    name=name,
                    labels=labels,
                    average=sum(daily) / len(daily),
                    peak=max(peak_days),
                    days_with_data=len(daily),
                )
            )
        rows.sort(key=lambda r: r.average, reverse=order == "highest_first")
        return rows

    found = call_api(
        tool="get_resource_metrics",
        audit_params={"metric": metric, "project": project, "days": days, "limit": limit, "order": order},
        fn=run,
    )
    if isinstance(found, ToolError):
        return found.model_dump(mode="json")
    return MetricsResult(
        data_source=f"Cloud Monitoring {spec.metric_type} ({mask_text(project)}), daily alignment, UTC",
        metric=metric,
        description=spec.description,
        unit=spec.unit,
        time_range=TimeRange(start=start.date().isoformat(), end=end.date().isoformat()),
        resources=found[:limit],
        truncated=len(found) > limit,
    ).model_dump(mode="json")
