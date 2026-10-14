"""Offline stand-in for BigQuery so `adk web` runs without cloud access. Data is synthetic."""

from __future__ import annotations

from typing import Any

_SUMMARY = [
    {
        "group_key": "Compute Engine",
        "currency": "USD",
        "gross_cost": 1200.0,
        "credits_total": -100.0,
        "net_cost": 1100.0,
    },
    {"group_key": "BigQuery", "currency": "USD", "gross_cost": 800.0, "credits_total": 0.0, "net_cost": 800.0},
    {"group_key": "Cloud Storage", "currency": "USD", "gross_cost": 300.0, "credits_total": -20.0, "net_cost": 280.0},
]
_TREND = [
    {"group_key": "Compute Engine", "currency": "USD", "current_cost": 300.0, "previous_cost": 240.0},
    {"group_key": "BigQuery", "currency": "USD", "current_cost": 190.0, "previous_cost": 200.0},
    {"group_key": "Cloud Run", "currency": "USD", "current_cost": 40.0, "previous_cost": 0.0},
]


class _FakeJob:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows
        self.total_bytes_billed = 0

    def result(self) -> list[dict[str, Any]]:
        return self._rows


class FakeBigQueryClient:
    def query(self, sql: str, job_config: Any = None) -> _FakeJob:
        return _FakeJob(list(_TREND if "previous_cost" in sql else _SUMMARY))
