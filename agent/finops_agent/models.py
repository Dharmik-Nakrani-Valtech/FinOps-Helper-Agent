"""Typed, structured tool results. Tools return these as dicts; errors are values, not exceptions."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel


class TimeRange(BaseModel):
    start: str  # inclusive, ISO date (UTC)
    end: str  # exclusive, ISO date (UTC)


class ToolError(BaseModel):
    ok: Literal[False] = False
    error_code: str
    message: str


class CostRow(BaseModel):
    group_key: str
    currency: str
    gross_cost: float
    credits: float  # negative numbers reduce cost
    net_cost: float  # gross_cost + credits


class TrendRow(BaseModel):
    group_key: str
    currency: str
    current_cost: float
    previous_cost: float
    change: float
    change_pct: float | None  # None when previous_cost == 0


class CostSummaryResult(BaseModel):
    ok: Literal[True] = True
    data_source: str
    time_range: TimeRange
    group_by: str
    rows: list[CostRow]
    truncated: bool
    bytes_billed: int
    note: str = "Net cost = cost + credits. Amounts are per currency; never summed across currencies."


class CostTrendResult(BaseModel):
    ok: Literal[True] = True
    data_source: str
    current_range: TimeRange
    previous_range: TimeRange
    group_by: str
    rows: list[TrendRow]
    truncated: bool
    bytes_billed: int
    note: str = "Net cost = cost + credits. Sorted by absolute increase. Per currency."


class ForecastRow(BaseModel):
    """Month-end projection for one currency. Both estimates assume the observed daily rate simply continues."""

    currency: str
    month_to_date: float  # net cost, first of the month to yesterday
    recent_daily_average: float  # net cost per day over the recent window
    month_to_date_daily_average: float | None  # None on the first day of the month (no complete day yet)
    projected_month_end_low: float
    projected_month_end_high: float
    summary: str  # plain sentence holding every number above, for the model to quote


class CostForecastResult(BaseModel):
    ok: Literal[True] = True
    data_source: str
    month: str  # YYYY-MM
    month_to_date_range: TimeRange | None  # None on the first day of the month
    recent_range: TimeRange
    days_elapsed: int  # complete days of the month so far
    days_remaining: int  # days still to come, today included
    rows: list[ForecastRow]
    truncated: bool
    assumptions: list[str]
    bytes_billed: int
    note: str = (
        "A straight-line projection, not a prediction: it ignores seasonality, planned changes and one-off charges. "
        "Net cost = cost + credits. Per currency, never summed across currencies."
    )


class Contributor(BaseModel):
    group_key: str
    current_cost: float
    previous_cost: float
    change: float
    share_of_change_pct: float | None  # change / total change of the filtered group; None when that total is 0


class ChangeBreakdown(BaseModel):
    dimension: str  # what the contributors are: "sku", "project" or "service"
    currency: str
    total_current: float
    total_previous: float
    total_change: float
    contributors: list[Contributor]  # largest absolute change first; totals cover every row, not just these


class DailySeries(BaseModel):
    group_key: str
    currency: str
    values: list[float]  # net cost per day, aligned with CostDailyResult.days; 0 for a day with no billing rows


class CostDailyResult(BaseModel):
    ok: Literal[True] = True
    data_source: str
    days: list[str]  # ISO dates (UTC), oldest first, complete days only
    group_by: str
    series: list[DailySeries]
    truncated: bool  # more groups exist than were returned (the highest-spend groups come first)
    bytes_billed: int
    note: str = "Net cost = cost + credits per usage day. Per currency, never summed across currencies."


class CostChangeResult(BaseModel):
    ok: Literal[True] = True
    data_source: str
    group_by: str
    group_value: str
    current_range: TimeRange
    previous_range: TimeRange
    breakdowns: list[ChangeBreakdown]
    facts: list[str]  # plain statements computed in code; the answer should quote these
    bytes_billed: int
    note: str = (
        "Shows where a change came from (contribution by dimension), not why it happened. "
        "Net cost = cost + credits, per currency."
    )


class Recommendation(BaseModel):
    recommender_type: str
    location: str
    resource: str | None
    description: str
    subtype: str
    state: str
    impact_category: str | None
    projected_cost_change: float | None  # raw from API; negative = cost decrease (VERIFY)
    currency: str | None
    projection_duration_days: float | None
    estimated_monthly_savings: float | None  # only set when the API projection covers exactly 30 days
    priority: str | None = None  # P1 (highest) to P4, as the API reports it
    recommender_label: str | None = None  # human name of the recommender that produced it


class RecommendationsResult(BaseModel):
    ok: Literal[True] = True
    data_source: str
    recommender_type: str
    locations: list[str]
    recommendations: list[Recommendation]
    truncated: bool
    note: str = "Savings are copied from the Recommender API cost projection, not computed."


class SavingsTotal(BaseModel):
    currency: str
    amount: float


class IdleResourcesResult(BaseModel):
    ok: Literal[True] = True
    data_source: str
    locations: list[str]
    recommendations: list[Recommendation]
    total_estimated_monthly_savings: list[SavingsTotal]  # sum of API-provided 30-day projections, per currency
    unquantified_count: int  # recommendations without a 30-day cost projection
    partial_errors: list[dict[str, str]]
    note: str = "Savings are copied from the Recommender API cost projection, not computed."


class RecommenderStatus(BaseModel):
    """What happened when one recommender was asked: it answered, was not allowed, does not apply, or failed."""

    recommender_id: str
    label: str
    status: Literal["ok", "no_permission", "not_applicable", "error"]
    locations: list[str]  # where it answered (status ok) or where it was tried
    count: int  # active recommendations returned
    detail: str | None = None  # first line of Google's reason for no_permission / error


class AllRecommendationsResult(BaseModel):
    ok: Literal[True] = True
    data_source: str
    recommendations: list[Recommendation]
    recommenders: list[RecommenderStatus]
    locations_probed: list[str]
    compute_resources_found: bool
    total_estimated_monthly_savings: list[SavingsTotal]  # sum of API-provided 30-day projections, per currency
    unquantified_count: int  # active recommendations without a 30-day cost projection
    truncated: bool
    warnings: list[str] = []
    note: str = (
        "Active recommendations from every supported recommender that answered. "
        "Savings are copied from the API cost projection, never computed."
    )


class AssetResource(BaseModel):
    name: str
    asset_type: str
    display_name: str
    location: str
    state: str
    labels: dict[str, str]


class AssetSearchResult(BaseModel):
    ok: Literal[True] = True
    data_source: str
    asset_type: str
    resources: list[AssetResource]
    truncated: bool


class TypeCount(BaseModel):
    asset_type: str
    count: int


class InventoryResult(BaseModel):
    ok: Literal[True] = True
    data_source: str
    total: int  # resources returned (capped; see truncated)
    by_type: list[TypeCount]  # counts over the returned resources, most numerous first
    resources: list[AssetResource]
    truncated: bool
    note: str = "Eventually consistent. Counts cover only the returned resources when truncated is true."


class MetricResource(BaseModel):
    name: str
    labels: dict[str, str]
    average: float  # mean of the daily means (fraction for CPU, bytes for sizes)
    peak: float  # highest daily maximum
    days_with_data: int


class MetricsResult(BaseModel):
    ok: Literal[True] = True
    data_source: str
    metric: str
    description: str
    unit: str  # "fraction" or "bytes"
    time_range: TimeRange
    resources: list[MetricResource]
    truncated: bool
    note: str = (
        "Daily-aligned Cloud Monitoring values. CPU fractions can exceed 1.0. Several series per resource are summed."
    )


class Finding(BaseModel):
    """One result of a rule check. Evidence is plain facts taken from tool data; no savings are estimated."""

    rule_id: str
    title: str
    category: Literal["tagging", "utilization", "spend"]
    severity: Literal["high", "medium", "low"]
    confidence: Literal["high", "medium", "low"]
    resource: str | None  # display name of one resource or group; None when the finding covers several
    evidence: list[str]
    recommended_action: str
    source: str  # data_source of the tool result the rule read


class SkippedRules(BaseModel):
    """Rules that could not run because a data tool failed."""

    rule_ids: list[str]
    error_code: str
    message: str


class RuleCheckResult(BaseModel):
    ok: Literal[True] = True
    data_source: str
    check_group: str
    rules_run: list[str]
    skipped: list[SkippedRules]
    findings: list[Finding]
    thresholds: dict[str, Any]
    limitations: list[str]
    note: str = (
        "Rule-based findings computed in code from the data tools; the thresholds are listed. "
        "They are indicators to review, not savings estimates."
    )
