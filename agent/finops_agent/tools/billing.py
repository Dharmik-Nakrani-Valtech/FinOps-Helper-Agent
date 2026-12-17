"""Billing tools: fixed, parameterized SQL over the standard usage cost export. The LLM never writes SQL."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from google.cloud import bigquery

from ..audit import mask_text
from ..config import Settings, load_settings
from ..models import (
    ChangeBreakdown,
    Contributor,
    CostChangeResult,
    CostDailyResult,
    CostRow,
    CostSummaryResult,
    CostTrendResult,
    DailySeries,
    TimeRange,
    ToolError,
    TrendRow,
)
from ._runner import render_sql, run_query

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

# explain_cost_change: filter on one dimension, break the change down by the other two.
_BREAKDOWNS = {"service": ("sku", "project"), "project": ("service", "sku"), "sku": ("service", "project")}
_DIMENSION_NAMES = {"service": "service", "project": "project", "sku": "SKU"}
EXPLAIN_TOP = 5  # contributors returned per breakdown
EXPLAIN_FETCH = 25  # rows read per query; totals come from a window function, so they cover every row
VALUE_MAX_LEN = 200
DAILY_SERIES_DAYS = 29  # the latest day plus a 28-day baseline for the anomaly rule
MAX_SERIES_DAYS = 60


def _today() -> date:
    return datetime.now(UTC).date()


def _err(code: str, message: str) -> dict[str, Any]:
    return ToolError(error_code=code, message=message).model_dump(mode="json")


def _ts(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def _source(settings: Settings) -> str:
    return f"BigQuery billing export {mask_text(settings.billing_table)} (usage_start_time, UTC)"


def _group_setup(group_by: str, label_key: str) -> tuple[str, list[bigquery.ScalarQueryParameter]] | ToolError:
    """Validate group_by and label_key; returns the fixed SQL expression and any extra query parameters."""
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


def _summarize(tool: str, start: date, end_excl: date, group_by: str, label_key: str, limit: int) -> dict[str, Any]:
    """Run the cost summary query for a date range and shape the rows into a result."""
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
        sql=render_sql("cost_summary", settings, "start_ts", group_expr),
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
        sql=render_sql("cost_trend", settings, "prev_start", group_expr),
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


def get_daily_cost_series(group_by: str, days: int = DAILY_SERIES_DAYS) -> dict[str, Any]:
    """Net cost per day for the highest-spend services, projects or SKUs, over the latest complete days.

    Used by the anomaly rule (SPEND-004); it is not given to the model. Days with no billing rows are 0.

    Args:
        group_by: One of "service", "project", "sku".
        days: How many complete days, ending yesterday (UTC), 7 to 60.

    Returns days (oldest first) and one zero-filled series per group, highest total first, capped at 25 groups.
    """
    if group_by not in ("service", "project", "sku"):
        return _err("INVALID_PARAM", "group_by must be one of ['project', 'service', 'sku']")
    if isinstance(days, bool) or not isinstance(days, int) or not 7 <= days <= MAX_SERIES_DAYS:
        return _err("INVALID_PARAM", f"days must be an integer between 7 and {MAX_SERIES_DAYS}")
    settings = load_settings()
    end_excl = _today()  # data is complete through yesterday
    start = end_excl - timedelta(days=days)
    params = [
        bigquery.ScalarQueryParameter("start_ts", "TIMESTAMP", _ts(start)),
        bigquery.ScalarQueryParameter("end_ts", "TIMESTAMP", _ts(end_excl)),
        bigquery.ScalarQueryParameter("group_limit", "INT64", MAX_ROWS + 1),
    ]
    outcome = run_query(
        tool="get_daily_cost_series",
        settings=settings,
        sql=render_sql("cost_daily", settings, "start_ts", _GROUP_EXPRS[group_by]),
        params=params,
        audit_params={"start": start, "end": end_excl, "group_by": group_by, "days": days},
    )
    if isinstance(outcome, ToolError):
        return outcome.model_dump(mode="json")
    rows, billed = outcome
    day_list = [(start + timedelta(days=i)).isoformat() for i in range(days)]
    index = {d: i for i, d in enumerate(day_list)}
    series: dict[tuple[int, str, str], list[float]] = {}
    for r in rows:
        rank = int(r["group_rank"])
        i = index.get(str(r["usage_day"]))
        if rank > MAX_ROWS or i is None:  # the extra group only shows that more exist; stray days are ignored
            continue
        values = series.setdefault((rank, str(r["group_key"]), str(r["currency"])), [0.0] * days)
        values[i] += float(r["net_cost"] or 0)
    return CostDailyResult(
        data_source=_source(settings),
        days=day_list,
        group_by=group_by,
        series=[DailySeries(group_key=k, currency=c, values=v) for (_, k, c), v in sorted(series.items())],
        truncated=any(int(r["group_rank"]) > MAX_ROWS for r in rows),
        bytes_billed=billed,
    ).model_dump(mode="json")


def explain_cost_change(group_by: str, group_value: str, window: str = "week_over_week") -> dict[str, Any]:
    """Where a cost change came from: the change of ONE service, project or SKU, broken down by the other dimensions.

    Compares the latest complete window with the previous one. Use after get_cost_trend or get_top_cost_drivers
    has shown which group changed.

    Args:
        group_by: What group_value is: "service", "project" or "sku".
        group_value: The exact name as the cost tools returned it (for example "Compute Engine").
        window: "week_over_week" (7 days vs prior 7) or "month_over_month" (30 days vs prior 30).

    Returns, per breakdown dimension and currency, the totals and the top contributors with their change and share
    of the total change, plus plain `facts` sentences. It shows what contributed, not why it happened.
    """
    days = WINDOWS.get(window)
    if days is None:
        return _err("INVALID_PARAM", f"window must be one of {sorted(WINDOWS)}")
    if group_by not in _BREAKDOWNS:
        return _err("INVALID_PARAM", f"group_by must be one of {sorted(_BREAKDOWNS)}")
    value = group_value.strip() if isinstance(group_value, str) else ""
    if not value or len(value) > VALUE_MAX_LEN or any(ord(ch) < 32 for ch in value):
        return _err("INVALID_PARAM", f"group_value must be 1 to {VALUE_MAX_LEN} printable characters")
    settings = load_settings()
    today = _today()
    cur_start, cur_end = today - timedelta(days=days), today
    prev_start, prev_end = cur_start - timedelta(days=days), cur_start
    # A project ID is logged under the key the audit log masks; service and SKU names are product names.
    audit_value = {"project": value} if group_by == "project" else {"group_value": value}
    breakdowns: list[ChangeBreakdown] = []
    facts: list[str] = []
    billed_total = 0
    for dimension in _BREAKDOWNS[group_by]:
        params = [
            bigquery.ScalarQueryParameter("cur_start", "TIMESTAMP", _ts(cur_start)),
            bigquery.ScalarQueryParameter("cur_end", "TIMESTAMP", _ts(cur_end)),
            bigquery.ScalarQueryParameter("prev_start", "TIMESTAMP", _ts(prev_start)),
            bigquery.ScalarQueryParameter("prev_end", "TIMESTAMP", _ts(prev_end)),
            bigquery.ScalarQueryParameter("filter_value", "STRING", value),
            bigquery.ScalarQueryParameter("row_limit", "INT64", EXPLAIN_FETCH),
        ]
        outcome = run_query(
            tool="explain_cost_change",
            settings=settings,
            sql=render_sql("cost_drilldown", settings, "prev_start", _GROUP_EXPRS[dimension], _GROUP_EXPRS[group_by]),
            params=params,
            audit_params={
                "group_by": group_by,
                "dimension": dimension,
                "window": window,
                "current_start": cur_start,
                "previous_start": prev_start,
                **audit_value,
            },
        )
        if isinstance(outcome, ToolError):
            return outcome.model_dump(mode="json")
        rows, billed = outcome
        billed_total += billed
        by_currency: dict[str, list[Any]] = {}
        for r in rows:
            by_currency.setdefault(str(r["currency"]), []).append(r)
        for currency, currency_rows in sorted(by_currency.items()):
            total_cur = float(currency_rows[0]["total_current"] or 0)
            total_prev = float(currency_rows[0]["total_previous"] or 0)
            total_change = total_cur - total_prev
            contributors = []
            for r in currency_rows[:EXPLAIN_TOP]:
                cur, prev = float(r["current_cost"] or 0), float(r["previous_cost"] or 0)
                contributors.append(
                    Contributor(
                        group_key=str(r["group_key"]),
                        current_cost=cur,
                        previous_cost=prev,
                        change=cur - prev,
                        share_of_change_pct=None if total_change == 0 else (cur - prev) / total_change * 100,
                    )
                )
            breakdowns.append(
                ChangeBreakdown(
                    dimension=dimension,
                    currency=currency,
                    total_current=total_cur,
                    total_previous=total_prev,
                    total_change=total_change,
                    contributors=contributors,
                )
            )
            top = contributors[0]
            if top.share_of_change_pct is not None:
                facts.append(
                    f"{group_by} '{value}' changed {total_change:+,.2f} {currency} in total; "
                    f"{_DIMENSION_NAMES[dimension]} '{top.group_key}' contributed {top.change:+,.2f} {currency} "
                    f"({top.share_of_change_pct:.0f}% of the change)."
                )
    if not breakdowns:
        return _err("NO_DATA", f"No cost was found for {group_by} '{value}' in either window.")
    return CostChangeResult(
        data_source=_source(settings),
        group_by=group_by,
        group_value=value,
        current_range=TimeRange(start=cur_start.isoformat(), end=cur_end.isoformat()),
        previous_range=TimeRange(start=prev_start.isoformat(), end=prev_end.isoformat()),
        breakdowns=breakdowns,
        facts=facts,
        bytes_billed=billed_total,
    ).model_dump(mode="json")
