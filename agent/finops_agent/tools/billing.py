"""Billing tools: fixed, parameterized SQL over the standard usage cost export. The LLM never writes SQL."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from google.cloud import bigquery

from ..audit import mask_text
from ..config import Settings, load_settings
from ..models import CostRow, CostSummaryResult, CostTrendResult, TimeRange, ToolError, TrendRow
from ._runner import load_template, run_query

MAX_RANGE_DAYS = 92
MAX_ROWS = 25
LABEL_KEY_MAX_LEN = 63

# group_by -> SQL expression. Values are fixed constants, never built from user input.
_GROUP_EXPRS = {
    "service": "service.description",
    "project": "IFNULL(project.id, '(no project)')",
    "sku": "sku.description",
    "label": "IFNULL((SELECT l.value FROM UNNEST(labels) AS l WHERE l.key = @label_key LIMIT 1), '(unlabeled)')",
}
PERIODS = ("last_month", "last_7_days", "last_30_days", "month_to_date")
WINDOWS = {"week_over_week": 7, "month_over_month": 30}


def _today() -> date:
    return datetime.now(UTC).date()


def _err(code: str, message: str) -> dict[str, Any]:
    return ToolError(error_code=code, message=message).model_dump(mode="json")


def _ts(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def _source(settings: Settings) -> str:
    return f"BigQuery billing export {mask_text(settings.billing_table)} (usage_start_time, UTC)"


def _group_setup(group_by: str, label_key: str) -> tuple[str, list[bigquery.ScalarQueryParameter]] | ToolError:
    if group_by not in _GROUP_EXPRS:
        return ToolError(error_code="INVALID_PARAM", message=f"group_by must be one of {sorted(_GROUP_EXPRS)}")
    extra: list[bigquery.ScalarQueryParameter] = []
    if group_by == "label":
        if not label_key or len(label_key) > LABEL_KEY_MAX_LEN:
            return ToolError(
                error_code="INVALID_PARAM",
                message=f"label_key is required (max {LABEL_KEY_MAX_LEN} chars) when group_by='label'",
            )
        extra.append(bigquery.ScalarQueryParameter("label_key", "STRING", label_key))
    return _GROUP_EXPRS[group_by], extra


def _render(template: str, settings: Settings, group_expr: str) -> str:
    # Only validated constants are substituted: the table (regex-checked config) and a fixed group expression.
    return load_template(template).replace("{table}", settings.billing_table).replace("{group_expr}", group_expr)


def _summarize(tool: str, start: date, end_excl: date, group_by: str, label_key: str, limit: int) -> dict[str, Any]:
    settings = load_settings()
    setup = _group_setup(group_by, label_key)
    if isinstance(setup, ToolError):
        return setup.model_dump(mode="json")
    group_expr, extra = setup
    params = [
        bigquery.ScalarQueryParameter("start_ts", "TIMESTAMP", _ts(start)),
        bigquery.ScalarQueryParameter("end_ts", "TIMESTAMP", _ts(end_excl)),
        bigquery.ScalarQueryParameter("row_limit", "INT64", limit + 1),
        *extra,
    ]
    outcome = run_query(
        tool=tool,
        settings=settings,
        sql=_render("cost_summary", settings, group_expr),
        params=params,
        audit_params={"start": start, "end": end_excl, "group_by": group_by, "limit": limit},
    )
    if isinstance(outcome, ToolError):
        return outcome.model_dump(mode="json")
    rows, billed = outcome
    result = CostSummaryResult(
        data_source=_source(settings),
        time_range=TimeRange(start=start.isoformat(), end=end_excl.isoformat()),
        group_by=group_by,
        rows=[
            CostRow(
                group_key=str(r["group_key"]),
                currency=str(r["currency"]),
                gross_cost=float(r["gross_cost"] or 0),
                credits=float(r["credits_total"] or 0),
                net_cost=float(r["net_cost"] or 0),
            )
            for r in rows[:limit]
        ],
        truncated=len(rows) > limit,
        bytes_billed=billed,
    )
    return result.model_dump(mode="json")


def get_cost_summary(start_date: str, end_date: str, group_by: str, label_key: str = "") -> dict[str, Any]:
    """Net cost per group for a date range, from the billing export.

    Args:
        start_date: First day, inclusive, ISO format YYYY-MM-DD (UTC).
        end_date: Last day, inclusive, ISO format YYYY-MM-DD (UTC). Range is capped at 92 days.
        group_by: One of "service", "project", "sku", "label".
        label_key: Required only when group_by is "label"; the label key to group by.

    Returns:
        A dict with rows (group_key, currency, gross_cost, credits, net_cost), data_source and
        time_range; or {"ok": false, "error_code", "message"}.
    """
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except (TypeError, ValueError):
        return _err("INVALID_PARAM", "start_date and end_date must be ISO dates (YYYY-MM-DD)")
    if end < start:
        return _err("INVALID_PARAM", "end_date must not be before start_date")
    if end > _today():
        return _err("INVALID_PARAM", "end_date must not be in the future")
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        return _err("RANGE_TOO_LARGE", f"date range is capped at {MAX_RANGE_DAYS} days")
    return _summarize("get_cost_summary", start, end + timedelta(days=1), group_by, label_key, MAX_ROWS)


def _period_range(period: str, today: date) -> tuple[date, date] | None:
    """Return (start inclusive, end exclusive) for a named period; data is complete through yesterday."""
    if period == "last_month":
        first_this = today.replace(day=1)
        return (first_this - timedelta(days=1)).replace(day=1), first_this
    if period == "last_7_days":
        return today - timedelta(days=7), today
    if period == "last_30_days":
        return today - timedelta(days=30), today
    if period == "month_to_date":
        return today.replace(day=1), today
    return None


def get_top_cost_drivers(period: str, n: int = 5, group_by: str = "service") -> dict[str, Any]:
    """Top N cost drivers (highest net cost) for a named period.

    Args:
        period: One of "last_month", "last_7_days", "last_30_days", "month_to_date".
        n: How many drivers to return, 1 to 25.
        group_by: One of "service", "project", "sku" (default "service").
    """
    today = _today()
    rng = _period_range(period, today)
    if rng is None:
        return _err("INVALID_PARAM", f"period must be one of {list(PERIODS)}")
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_ROWS:
        return _err("INVALID_PARAM", f"n must be an integer between 1 and {MAX_ROWS}")
    if group_by == "label":
        return _err("INVALID_PARAM", "use get_cost_summary for label grouping")
    start, end = rng
    if start >= end:
        return _err("NO_DATA", "the requested period has no complete days yet")
    return _summarize("get_top_cost_drivers", start, end, group_by, "", n)


def get_cost_trend(group_by: str, window: str = "week_over_week", label_key: str = "") -> dict[str, Any]:
    """Compare net cost of the latest complete window against the previous one, per group.

    Args:
        group_by: One of "service", "project", "sku", "label".
        window: "week_over_week" (7 days vs prior 7) or "month_over_month" (30 days vs prior 30).
        label_key: Required only when group_by is "label".

    Returns rows sorted by absolute increase, with change and change_pct (null if previous was 0).
    """
    days = WINDOWS.get(window)
    if days is None:
        return _err("INVALID_PARAM", f"window must be one of {sorted(WINDOWS)}")
    settings = load_settings()
    setup = _group_setup(group_by, label_key)
    if isinstance(setup, ToolError):
        return setup.model_dump(mode="json")
    group_expr, extra = setup
    today = _today()
    cur_start, cur_end = today - timedelta(days=days), today
    prev_start, prev_end = cur_start - timedelta(days=days), cur_start
    params = [
        bigquery.ScalarQueryParameter("cur_start", "TIMESTAMP", _ts(cur_start)),
        bigquery.ScalarQueryParameter("cur_end", "TIMESTAMP", _ts(cur_end)),
        bigquery.ScalarQueryParameter("prev_start", "TIMESTAMP", _ts(prev_start)),
        bigquery.ScalarQueryParameter("prev_end", "TIMESTAMP", _ts(prev_end)),
        bigquery.ScalarQueryParameter("row_limit", "INT64", MAX_ROWS + 1),
        *extra,
    ]
    outcome = run_query(
        tool="get_cost_trend",
        settings=settings,
        sql=_render("cost_trend", settings, group_expr),
        params=params,
        audit_params={"group_by": group_by, "window": window, "current_start": cur_start, "previous_start": prev_start},
    )
    if isinstance(outcome, ToolError):
        return outcome.model_dump(mode="json")
    rows, billed = outcome
    trend_rows = []
    for r in rows[:MAX_ROWS]:
        cur, prev = float(r["current_cost"] or 0), float(r["previous_cost"] or 0)
        trend_rows.append(
            TrendRow(
                group_key=str(r["group_key"]),
                currency=str(r["currency"]),
                current_cost=cur,
                previous_cost=prev,
                change=cur - prev,
                change_pct=None if prev == 0 else (cur - prev) / abs(prev) * 100,
            )
        )
    return CostTrendResult(
        data_source=_source(settings),
        current_range=TimeRange(start=cur_start.isoformat(), end=cur_end.isoformat()),
        previous_range=TimeRange(start=prev_start.isoformat(), end=prev_end.isoformat()),
        group_by=group_by,
        rows=trend_rows,
        truncated=len(rows) > MAX_ROWS,
        bytes_billed=billed,
    ).model_dump(mode="json")
