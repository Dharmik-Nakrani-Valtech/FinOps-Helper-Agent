"""Month-end forecast: a simple straight-line projection computed in code from the billing summary tool.

The model only quotes the result and its assumptions. Two daily rates are used (the last 7 complete days, and the
month so far) and the projection is shown as the range between them; no trend, season or planned change is modelled.
"""

from __future__ import annotations

import calendar
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any

from ..audit import log_tool_call
from ..models import CostForecastResult, ForecastRow, TimeRange, ToolError
from .billing import get_cost_summary

RECENT_DAYS = 7
# Grouped by project: few groups, so the per-query row cap rarely cuts off part of the total.
GROUP_BY = "project"

ASSUMPTIONS = [
    f"Daily spend continues at the observed rate: the average of the last {RECENT_DAYS} complete days, and the "
    "average of the month so far; the range runs between the two projections.",
    "Seasonality, planned launches or shutdowns, price changes and one-off charges are not modelled.",
    "Credits are assumed to keep arriving as in the observed days; credits that end or are applied late change the "
    "result.",
    "Days are UTC usage days from the billing export; the invoice can differ (taxes, adjustments, late usage).",
]


def _today() -> date:
    return datetime.now(UTC).date()


def _err(code: str, message: str) -> dict[str, Any]:
    return ToolError(error_code=code, message=message).model_dump(mode="json")


def _net_by_currency(result: dict[str, Any]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for row in result["rows"]:
        totals[row["currency"]] = totals.get(row["currency"], 0.0) + row["net_cost"]
    return totals


def forecast_month_end() -> dict[str, Any]:
    """Project this month's net cost at month end from the spend so far, per currency (straight-line, in code).

    Returns month-to-date spend, the two daily averages used, a projected range (low and high), the assumptions,
    and whether the totals are partial; or {"ok": false, "error_code", "message"}. It is a rough projection, not
    a prediction: it ignores seasonality, planned changes and one-off charges.
    """
    started = time.perf_counter()
    today = _today()
    yesterday = today - timedelta(days=1)  # complete days only
    month_start = today.replace(day=1)
    days_in_month = calendar.monthrange(today.year, today.month)[1]
    elapsed = today.day - 1
    remaining = days_in_month - elapsed

    recent_start = yesterday - timedelta(days=RECENT_DAYS - 1)
    recent = get_cost_summary(recent_start.isoformat(), yesterday.isoformat(), GROUP_BY)
    if not recent.get("ok"):
        return recent
    month: dict[str, Any] | None = None
    if elapsed > 0:
        month = get_cost_summary(month_start.isoformat(), yesterday.isoformat(), GROUP_BY)
        if not month.get("ok"):
            return month

    recent_totals = _net_by_currency(recent)
    month_totals = _net_by_currency(month) if month else {}
    currencies = sorted(set(recent_totals) | set(month_totals))
    if not currencies:
        return _err("NO_DATA", "no billing rows for the last complete days, so there is nothing to project")

    rows: list[ForecastRow] = []
    for cur in currencies:
        mtd = month_totals.get(cur, 0.0)
        recent_rate = recent_totals.get(cur, 0.0) / RECENT_DAYS
        mtd_rate = mtd / elapsed if elapsed > 0 else None
        projections = [mtd + recent_rate * remaining]
        if mtd_rate is not None:
            projections.append(mtd + mtd_rate * remaining)
        low, high = min(projections), max(projections)
        rate_text = f"{recent_rate:,.2f} {cur} per day over the last {RECENT_DAYS} days"
        if mtd_rate is not None:
            rate_text += f" and {mtd_rate:,.2f} {cur} per day this month"
        rows.append(
            ForecastRow(
                currency=cur,
                month_to_date=round(mtd, 2),
                recent_daily_average=round(recent_rate, 2),
                month_to_date_daily_average=None if mtd_rate is None else round(mtd_rate, 2),
                projected_month_end_low=round(low, 2),
                projected_month_end_high=round(high, 2),
                summary=(
                    f"{cur}: {mtd:,.2f} {cur} so far this month; at {rate_text}, month end is projected at "
                    f"{low:,.2f} to {high:,.2f} {cur} ({remaining} days remaining)."
                ),
            )
        )

    truncated = bool(recent["truncated"] or (month and month["truncated"]))
    assumptions = list(ASSUMPTIONS)
    if truncated:
        assumptions.append("More projects exist than were returned, so the totals, and the projection, are partial.")
    if elapsed == 0:
        assumptions.append("It is the first day of the month, so only the recent-days rate is available.")
    result = CostForecastResult(
        data_source=str(recent["data_source"]),
        month=f"{today.year:04d}-{today.month:02d}",
        month_to_date_range=TimeRange(start=month_start.isoformat(), end=today.isoformat()) if elapsed > 0 else None,
        recent_range=TimeRange(start=recent_start.isoformat(), end=today.isoformat()),
        days_elapsed=elapsed,
        days_remaining=remaining,
        rows=rows,
        truncated=truncated,
        assumptions=assumptions,
        bytes_billed=int(recent["bytes_billed"]) + (int(month["bytes_billed"]) if month else 0),
    )
    log_tool_call(
        tool="forecast_month_end",
        params={"month": result.month},
        status="ok",
        row_count=len(rows),
        bytes_billed=result.bytes_billed,
        latency_ms=(time.perf_counter() - started) * 1000,
    )
    return result.model_dump(mode="json")
