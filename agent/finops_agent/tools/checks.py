"""Rule-check tool: runs the standard FinOps rules over data from the existing read-only tools.

The model only picks a check group. Which data is read, which thresholds apply and which findings exist is
decided in code (see rules.py); every underlying call is audit-logged by the data tool that makes it.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Any

from .. import rules
from ..audit import log_tool_call
from ..models import Finding, RuleCheckResult, SkippedRules, ToolError
from .assets import MAX_INVENTORY, get_inventory
from .billing import get_cost_summary, get_cost_trend, get_daily_cost_series
from .metrics import MAX_RESULTS as METRICS_MAX_RESULTS
from .metrics import get_resource_metrics

CHECK_GROUPS = ("all", "labels", "utilization", "spend")
SPEND_WINDOW_DAYS = 30
MIN_DAYS_WITH_DATA = 7  # fewer days than this (or than util_days, if smaller) is too little history to judge


def _today() -> datetime:
    return datetime.now(UTC)


def _err(code: str, message: str) -> dict[str, Any]:
    return ToolError(error_code=code, message=message).model_dump(mode="json")


def run_finops_checks(check_group: str = "all") -> dict[str, Any]:
    """Run the standard FinOps rule checks on the connected project and return the findings.

    Args:
        check_group: One of "all", "labels" (missing required labels on resources and on spend),
            "utilization" (VMs and Cloud SQL instances with persistently low CPU), "spend" (sharp or new
            cost increases against the previous week, one service dominating the bill, heavy credit use, a day
            whose cost is far above the service's typical day).

    Returns findings (rule_id, title, severity, confidence, evidence, recommended_action, source), the
    thresholds used, rules that could not run, and limitations; or {"ok": false, "error_code", "message"}.
    Findings are rule-based indicators to review; they contain no savings estimates.
    """
    if check_group not in CHECK_GROUPS:
        return _err("INVALID_PARAM", f"check_group must be one of {list(CHECK_GROUPS)}")
    start = time.perf_counter()
    try:
        th = rules.load_thresholds()
    except ValueError as exc:
        return _err("INVALID_CONFIG", str(exc))
    groups = [g for g in CHECK_GROUPS[1:] if check_group in ("all", g)]
    end = _today().date() - timedelta(days=1)  # complete days only
    begin = end - timedelta(days=SPEND_WINDOW_DAYS - 1)

    findings: list[Finding] = []
    skipped: list[SkippedRules] = []
    run: list[str] = []
    limitations = [
        "Findings are indicators from fixed rules, not savings estimates; quantified savings come only from "
        "the Recommender API (optimization tools).",
    ]

    def fetch(rule_ids: tuple[str, ...], result: dict[str, Any]) -> dict[str, Any] | None:
        """The tool result if it succeeded; otherwise record the rules as skipped and return None."""
        if result.get("ok"):
            run.extend(rule_ids)
            return result
        skipped.append(
            SkippedRules(
                rule_ids=list(rule_ids),
                error_code=str(result.get("error_code", "ERROR")),
                message=str(result.get("message", "The data source failed.")),
            )
        )
        return None

    if "labels" in groups:
        inventory = fetch(("LBL-001",), get_inventory(MAX_INVENTORY))
        if inventory is not None:
            findings += rules.check_missing_labels(inventory, th.required_labels)
            if inventory["truncated"]:
                limitations.append(f"Inventory is capped at {MAX_INVENTORY} resources; more exist.")
        for key in th.required_labels:
            summary = fetch(
                ("LBL-002",), get_cost_summary(begin.isoformat(), end.isoformat(), "label", label_key=key)
            )
            if summary is not None:
                findings += rules.check_unlabeled_spend(key, summary, th.unlabeled_spend_pct, th.min_amount)

    if "utilization" in groups:
        min_days = min(MIN_DAYS_WITH_DATA, th.util_days)
        for rule_id, metric, kind in (("UTIL-001", "vm_cpu", "VM"), ("UTIL-002", "cloudsql_cpu", "Cloud SQL")):
            metrics = fetch((rule_id,), get_resource_metrics(metric, th.util_days, METRICS_MAX_RESULTS, "lowest_first"))
            if metrics is None:
                continue
            findings += rules.check_low_utilization(rule_id, kind, metrics, th, min_days)
            if metrics["truncated"]:
                # Least-used first, so what is cut off is the busy end, which these rules never flag.
                limitations.append(
                    f"{kind} CPU: more than {METRICS_MAX_RESULTS} resources exist; the {METRICS_MAX_RESULTS} "
                    "least used were checked."
                )
        limitations.append("CPU is the only utilization signal; memory, disk and network are not checked.")

    if "spend" in groups:
        trend = fetch(("SPEND-001",), get_cost_trend("service", "week_over_week"))
        if trend is not None:
            findings += rules.check_spend_spikes(trend, th.spike_pct, th.min_amount)
        summary = fetch(("SPEND-002", "SPEND-003"), get_cost_summary(begin.isoformat(), end.isoformat(), "service"))
        if summary is not None:
            findings += rules.check_spend_concentration(summary, th.concentration_pct, th.min_amount)
            findings += rules.check_credit_dependence(summary, th.credits_pct, th.min_amount)
        series = fetch(("SPEND-004",), get_daily_cost_series("service"))
        if series is not None:
            findings += rules.check_cost_anomalies(series, th.anomaly_score, th.min_amount)
            if series["truncated"]:
                limitations.append("Anomaly check: more than 25 services exist; the 25 with most spend were checked.")
            limitations.append(
                "Anomaly check judges only the latest complete day against the median of the 28 days before it; "
                "weekly patterns are not modelled and the newest day's billing data can still be arriving."
            )

    sources = sorted({f.source for f in findings})
    result = RuleCheckResult(
        data_source="; ".join(sources) if sources else "Rule checks over Cloud Asset Inventory, Cloud Monitoring "
        "and the BigQuery billing export (no findings)",
        check_group=check_group,
        rules_run=sorted(set(run)),
        skipped=skipped,
        findings=findings,
        thresholds=th.as_dict(),
        limitations=limitations,
    )
    log_tool_call(
        tool="run_finops_checks",
        params={"check_group": check_group},
        status="ok",
        row_count=len(findings),
        latency_ms=(time.perf_counter() - start) * 1000,
    )
    return result.model_dump(mode="json")
