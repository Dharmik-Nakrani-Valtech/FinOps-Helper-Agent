"""Typed, structured tool results. Tools return these as dicts; errors are values, not exceptions."""

from __future__ import annotations

from typing import Literal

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
