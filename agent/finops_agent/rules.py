"""Standard FinOps rules: pure functions over tool results. The LLM never decides a finding; code does.

Each rule reads the dict a data tool returned and yields typed Findings with plain evidence. No savings are
estimated here (quantified savings only come from the Recommender API). Thresholds are configurable by
environment variable; the defaults are common FinOps starting points, NOT approved Valtech values (VERIFY R1).
"""

from __future__ import annotations

import math
import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from typing import Any, Literal

from .models import Finding
from .tools.assets import ASSET_TYPES, LABEL_KEY_RE

MAX_REQUIRED_LABELS = 5  # each key costs one billing query
MAX_FINDINGS_PER_RULE = 10
MAX_EXAMPLES = 5
ANOMALY_BASELINE_DAYS = 28  # complete days before the day being judged
ANOMALY_MIN_ACTIVE_DAYS = 14  # baseline days with positive cost needed; fewer is a new or sporadic group
ANOMALY_MIN_SPREAD_PCT = 5.0  # the spread is never taken as less than this share of the typical day

RULES_BY_GROUP: dict[str, tuple[str, ...]] = {
    "labels": ("LBL-001", "LBL-002"),
    "utilization": ("UTIL-001", "UTIL-002"),
    "spend": ("SPEND-001", "SPEND-002", "SPEND-003", "SPEND-004"),
}


@dataclass(frozen=True)
class Thresholds:
    """Rule limits. Defaults are starting points to be confirmed by the Valtech FinOps owner (VERIFY R1)."""

    required_labels: tuple[str, ...] = ("environment", "owner", "cost-center")
    util_days: int = 14  # complete days of CPU history (the metrics tool allows 1 to 14)
    idle_avg_cpu: float = 0.05  # fraction of 1.0
    idle_peak_cpu: float = 0.20
    unlabeled_spend_pct: float = 20.0
    spike_pct: float = 30.0
    concentration_pct: float = 60.0  # one service's share of net spend
    credits_pct: float = 20.0  # credits as a share of gross spend
    anomaly_score: float = 4.0  # SPEND-004: how many robust standard deviations above the typical day
    min_amount: float = 50.0  # materiality, in the billing currency; smaller amounts never raise a finding

    def as_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["required_labels"] = list(self.required_labels)
        return out


def _number(name: str, default: float, low: float, high: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number") from None
    if not low <= value <= high:  # also rejects NaN
        raise ValueError(f"{name} must be between {low:g} and {high:g}")
    return value


def base_thresholds() -> Thresholds:
    """Thresholds from FINOPS_* environment variables (validated); defaults when unset. Raises ValueError."""
    default = Thresholds()
    raw_labels = os.environ.get("FINOPS_REQUIRED_LABELS")
    if raw_labels is None:
        labels = default.required_labels
    else:
        labels = tuple(x.strip() for x in raw_labels.split(",") if x.strip())
        if len(labels) > MAX_REQUIRED_LABELS or not all(LABEL_KEY_RE.match(x) for x in labels):
            raise ValueError(
                f"FINOPS_REQUIRED_LABELS must be up to {MAX_REQUIRED_LABELS} comma-separated GCP label keys"
            )
    return Thresholds(
        required_labels=labels,
        util_days=int(_number("FINOPS_UTIL_DAYS", default.util_days, 1, 14)),
        idle_avg_cpu=_number("FINOPS_IDLE_AVG_CPU", default.idle_avg_cpu, 0.0, 1.0),
        idle_peak_cpu=_number("FINOPS_IDLE_PEAK_CPU", default.idle_peak_cpu, 0.0, 1.0),
        unlabeled_spend_pct=_number("FINOPS_UNLABELED_SPEND_PCT", default.unlabeled_spend_pct, 0.0, 100.0),
        spike_pct=_number("FINOPS_SPIKE_PCT", default.spike_pct, 0.0, 10000.0),
        concentration_pct=_number("FINOPS_CONCENTRATION_PCT", default.concentration_pct, 0.0, 100.0),
        credits_pct=_number("FINOPS_CREDITS_PCT", default.credits_pct, 0.0, 100.0),
        anomaly_score=_number("FINOPS_ANOMALY_SCORE", default.anomaly_score, 1.0, 100.0),
        min_amount=_number("FINOPS_MIN_AMOUNT", default.min_amount, 0.0, 1e9),
    )


# Numeric thresholds a customer may override, with their allowed range; the same limits the environment uses.
NUMERIC_BOUNDS: dict[str, tuple[float, float]] = {
    "util_days": (1, 14),
    "idle_avg_cpu": (0.0, 1.0),
    "idle_peak_cpu": (0.0, 1.0),
    "unlabeled_spend_pct": (0.0, 100.0),
    "spike_pct": (0.0, 10000.0),
    "concentration_pct": (0.0, 100.0),
    "credits_pct": (0.0, 100.0),
    "anomaly_score": (1.0, 100.0),
    "min_amount": (0.0, 1e9),
}
OVERRIDABLE = ("required_labels", *NUMERIC_BOUNDS)

_overrides: ContextVar[dict[str, Any] | None] = ContextVar("finops_threshold_overrides", default=None)


def parse_overrides(raw: object) -> dict[str, Any]:
    """Validate per-customer threshold overrides: only known keys, same limits as the environment.

    Returns a JSON-friendly dict holding only the keys given. Raises ValueError with a plain message.
    """
    if not isinstance(raw, dict):
        raise ValueError("overrides must be an object")
    clean: dict[str, Any] = {}
    for key, value in raw.items():
        if key not in OVERRIDABLE:
            raise ValueError(f"unknown setting '{key}'")
        if key == "required_labels":
            if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
                raise ValueError("required_labels must be a list of label keys")
            if len(value) > MAX_REQUIRED_LABELS or not all(LABEL_KEY_RE.match(x) for x in value):
                raise ValueError(f"required_labels must be up to {MAX_REQUIRED_LABELS} valid GCP label keys")
            clean[key] = list(value)
            continue
        low, high = NUMERIC_BOUNDS[key]
        if isinstance(value, bool) or not isinstance(value, int | float) or math.isnan(value):
            raise ValueError(f"{key} must be a number")
        if not low <= value <= high:
            raise ValueError(f"{key} must be between {low:g} and {high:g}")
        if key == "util_days" and int(value) != value:
            raise ValueError("util_days must be a whole number")
        clean[key] = int(value) if key == "util_days" else float(value)
    return clean


@contextmanager
def use_threshold_overrides(overrides: dict[str, Any] | None) -> Iterator[None]:
    """Apply per-customer overrides to load_thresholds() inside the block (per request/task)."""
    token = _overrides.set(overrides or None)
    try:
        yield
    finally:
        _overrides.reset(token)


def load_thresholds() -> Thresholds:
    """Effective thresholds: per-customer overrides, over environment variables, over the defaults.

    Overrides are re-validated here, so a bad stored value raises ValueError instead of weakening a rule.
    """
    base = base_thresholds()
    raw = _overrides.get()
    if not raw:
        return base
    clean = parse_overrides(raw)
    if "required_labels" in clean:
        clean["required_labels"] = tuple(clean["required_labels"])
    return replace(base, **clean)


def _display(name: str) -> str:
    """Resource name without a leading '<project>:' (Cloud SQL database IDs carry the project)."""
    return name.split(":", 1)[-1]


def check_missing_labels(inventory: dict[str, Any], required: tuple[str, ...]) -> list[Finding]:
    """LBL-001: resources of label-capable types that lack required labels, one finding per resource type."""
    if not required:
        return []
    supported = set(ASSET_TYPES.values())
    totals: dict[str, int] = {}
    missing: dict[str, list[tuple[str, list[str]]]] = {}
    for res in inventory["resources"]:
        asset_type = res["asset_type"]
        if asset_type not in supported:
            continue
        totals[asset_type] = totals.get(asset_type, 0) + 1
        absent = [k for k in required if k not in res["labels"]]
        if absent:
            missing.setdefault(asset_type, []).append((res["display_name"], absent))
    # A capped inventory may omit resources, so the finding is less certain.
    confidence: Literal["medium", "high"] = "medium" if inventory["truncated"] else "high"
    findings = []
    for asset_type, items in sorted(missing.items()):
        short = asset_type.split("/")[-1]
        examples = "; ".join(f"{name} (missing {', '.join(keys)})" for name, keys in items[:MAX_EXAMPLES])
        findings.append(
            Finding(
                rule_id="LBL-001",
                title=f"{len(items)} of {totals[asset_type]} {short} resources lack required labels",
                category="tagging",
                severity="low",
                confidence=confidence,
                resource=None,
                evidence=[f"Required labels: {', '.join(required)}.", f"Examples: {examples}."],
                recommended_action="Add the missing labels so spend can be allocated to an owner and environment.",
                source=str(inventory["data_source"]),
            )
        )
    return findings[:MAX_FINDINGS_PER_RULE]


def check_unlabeled_spend(
    label_key: str, summary: dict[str, Any], threshold_pct: float, min_amount: float
) -> list[Finding]:
    """LBL-002: share of net spend with no value for a required label, per currency."""
    totals: dict[str, float] = {}
    unlabeled: dict[str, float] = {}
    for row in summary["rows"]:
        cur = row["currency"]
        totals[cur] = totals.get(cur, 0.0) + row["net_cost"]
        if row["group_key"] == "(unlabeled)":
            unlabeled[cur] = unlabeled.get(cur, 0.0) + row["net_cost"]
    rng = summary["time_range"]
    findings = []
    for cur, amount in sorted(unlabeled.items()):
        total = totals[cur]
        if total <= 0 or amount < min_amount:
            continue
        pct = amount / total * 100
        if pct < threshold_pct:
            continue
        evidence = [
            f"{amount:,.2f} {cur} of {total:,.2f} {cur} net spend ({pct:.1f}%) has no '{label_key}' label.",
            f"Period {rng['start']} to {rng['end']} (end exclusive).",
        ]
        if summary["truncated"]:
            evidence.append("The label has more values than were returned, so the total, and the share, is partial.")
        findings.append(
            Finding(
                rule_id="LBL-002",
                title=f"{pct:.0f}% of spend is not allocated by the '{label_key}' label",
                category="tagging",
                severity="medium",
                confidence="low" if summary["truncated"] else "high",
                resource=None,
                evidence=evidence,
                recommended_action=f"Label the resources behind the unlabeled spend with '{label_key}'.",
                source=str(summary["data_source"]),
            )
        )
    return findings


def check_low_utilization(
    rule_id: str, kind: str, metrics: dict[str, Any], t: Thresholds, min_days: int
) -> list[Finding]:
    """UTIL-001 / UTIL-002: resources whose average and peak CPU both stay below the idle thresholds."""
    rng = metrics["time_range"]
    findings = []
    for res in metrics["resources"]:
        if res["days_with_data"] < min_days:  # too little history to judge (new resource, gaps in data)
            continue
        if res["average"] >= t.idle_avg_cpu or res["peak"] >= t.idle_peak_cpu:
            continue
        name = _display(res["name"])
        findings.append(
            Finding(
                rule_id=rule_id,
                title=f"Low CPU utilization on {kind} {name}",
                category="utilization",
                severity="medium",
                confidence="medium",
                resource=name,
                evidence=[
                    f"Average CPU {res['average']:.1%} and highest daily peak {res['peak']:.1%} over "
                    f"{res['days_with_data']} day(s), {rng['start']} to {rng['end']} (end exclusive).",
                    f"Thresholds: average below {t.idle_avg_cpu:.0%} and peak below {t.idle_peak_cpu:.0%}.",
                ],
                recommended_action=(
                    "Confirm with the owner whether it is still needed; consider stopping or rightsizing. "
                    "Memory, disk, network and scheduled jobs are not checked here."
                ),
                source=str(metrics["data_source"]),
            )
        )
    return findings[:MAX_FINDINGS_PER_RULE]


def check_spend_spikes(trend: dict[str, Any], spike_pct: float, min_amount: float) -> list[Finding]:
    """SPEND-001: groups whose net cost rose sharply against the previous window, or appeared from nothing."""
    cur_rng, prev_rng = trend["current_range"], trend["previous_range"]
    findings = []
    for row in trend["rows"]:
        cur, prev, currency = row["current_cost"], row["previous_cost"], row["currency"]
        change = cur - prev
        severity: Literal["medium", "low"]
        windows = (
            f"Current {cur_rng['start']} to {cur_rng['end']}, previous {prev_rng['start']} to {prev_rng['end']} "
            "(ends exclusive)."
        )
        if prev > 0 and change >= min_amount and change / prev * 100 >= spike_pct:
            title = f"Spend on {row['group_key']} rose {change / prev * 100:.0f}% against the previous window"
            evidence = [f"{prev:,.2f} {currency} to {cur:,.2f} {currency} (+{change:,.2f} {currency}).", windows]
            severity = "medium"
        elif prev <= 0 and cur >= min_amount:
            title = f"New spend on {row['group_key']}"
            evidence = [f"{cur:,.2f} {currency} now, no positive cost in the previous window.", windows]
            severity = "low"
        else:
            continue
        findings.append(
            Finding(
                rule_id="SPEND-001",
                title=title,
                category="spend",
                severity=severity,
                confidence="high",
                resource=str(row["group_key"]),
                evidence=evidence,
                recommended_action="Check whether the increase is planned; if not, find the change that caused it.",
                source=str(trend["data_source"]),
            )
        )
    return findings[:MAX_FINDINGS_PER_RULE]


def check_spend_concentration(summary: dict[str, Any], threshold_pct: float, min_amount: float) -> list[Finding]:
    """SPEND-002: one service accounts for most of the net spend of a currency (needs at least two services)."""
    by_currency: dict[str, list[dict[str, Any]]] = {}
    for row in summary["rows"]:
        by_currency.setdefault(row["currency"], []).append(row)
    rng = summary["time_range"]
    findings = []
    for cur, rows in sorted(by_currency.items()):
        total = sum(r["net_cost"] for r in rows)
        top = max(rows, key=lambda r: r["net_cost"])
        if len(rows) < 2 or total <= 0 or top["net_cost"] < min_amount:
            continue
        pct = top["net_cost"] / total * 100
        if pct < threshold_pct:
            continue
        evidence = [
            f"{top['group_key']} is {top['net_cost']:,.2f} {cur} of {total:,.2f} {cur} net spend ({pct:.1f}%).",
            f"Period {rng['start']} to {rng['end']} (end exclusive).",
        ]
        if summary["truncated"]:
            evidence.append("More services exist than were returned, so the total is partial and the share overstated.")
        findings.append(
            Finding(
                rule_id="SPEND-002",
                title=f"{pct:.0f}% of spend is on one service: {top['group_key']}",
                category="spend",
                severity="low",
                confidence="low" if summary["truncated"] else "high",
                resource=str(top["group_key"]),
                evidence=evidence,
                recommended_action="Review that service first: its cost drivers decide most of the bill.",
                source=str(summary["data_source"]),
            )
        )
    return findings


def check_credit_dependence(summary: dict[str, Any], threshold_pct: float, min_amount: float) -> list[Finding]:
    """SPEND-003: credits cover a large share of gross spend, so net spend rises toward gross when they end."""
    gross: dict[str, float] = {}
    credits: dict[str, float] = {}
    for row in summary["rows"]:
        cur = row["currency"]
        gross[cur] = gross.get(cur, 0.0) + row["gross_cost"]
        credits[cur] = credits.get(cur, 0.0) + row["credits"]
    rng = summary["time_range"]
    findings = []
    for cur in sorted(gross):
        used = -credits[cur]  # credits are negative numbers
        if gross[cur] <= 0 or used < min_amount:
            continue
        pct = used / gross[cur] * 100
        if pct < threshold_pct:
            continue
        evidence = [
            f"Credits of {used:,.2f} {cur} offset {pct:.1f}% of {gross[cur]:,.2f} {cur} gross spend.",
            f"Period {rng['start']} to {rng['end']} (end exclusive).",
        ]
        if summary["truncated"]:
            evidence.append("More services exist than were returned, so these totals are partial.")
        findings.append(
            Finding(
                rule_id="SPEND-003",
                title=f"Credits cover {pct:.0f}% of gross spend",
                category="spend",
                severity="low",
                confidence="low" if summary["truncated"] else "high",
                resource=None,
                evidence=evidence,
                recommended_action="Check when the credits end; net spend would then move toward gross spend.",
                source=str(summary["data_source"]),
            )
        )
    return findings


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def check_cost_anomalies(series: dict[str, Any], score_limit: float, min_amount: float) -> list[Finding]:
    """SPEND-004: the latest complete day costs far more than the group's own typical day.

    Typical day = median of the 28 days before it; spread = 1.4826 x the median absolute deviation (a robust
    standard deviation, so earlier spikes barely move it), at least 5% of the typical day. A finding needs the
    excess to be at least `min_amount` AND at least `score_limit` spreads. Groups with fewer than 14 active baseline
    days are skipped (new spend is SPEND-001's job). Only increases are flagged.
    """
    days = series["days"]
    if len(days) < ANOMALY_BASELINE_DAYS + 1:
        return []
    latest_day = days[-1]
    base_from, base_to = days[-ANOMALY_BASELINE_DAYS - 1], days[-2]
    hits: list[tuple[float, Finding]] = []
    for row in series["series"]:
        values = row["values"][-ANOMALY_BASELINE_DAYS - 1 :]
        baseline, latest = values[:-1], values[-1]
        if sum(1 for v in baseline if v > 0) < ANOMALY_MIN_ACTIVE_DAYS:
            continue
        typical = _median(baseline)
        if typical <= 0:
            continue
        spread = max(1.4826 * _median([abs(v - typical) for v in baseline]), typical * ANOMALY_MIN_SPREAD_PCT / 100)
        excess = latest - typical
        score = excess / spread
        if excess < min_amount or score < score_limit:
            continue
        cur, name = row["currency"], str(row["group_key"])
        hits.append(
            (
                excess,
                Finding(
                    rule_id="SPEND-004",
                    title=f"Unusual daily cost on {name}: {latest / typical:.1f}x its typical day",
                    category="spend",
                    severity="medium",
                    confidence="medium",
                    resource=name,
                    evidence=[
                        f"{latest_day}: {latest:,.2f} {cur}, against a typical day of {typical:,.2f} {cur} "
                        f"(+{excess:,.2f} {cur}, {score:.1f} spreads above; threshold {score_limit:g}).",
                        f"Typical day = median of {base_from} to {base_to} (UTC usage days, net of credits).",
                    ],
                    recommended_action=(
                        "Find what changed on that day (new or resized workload, traffic burst, misconfiguration, "
                        "one-off charge) and watch the next days; it may be a single-day event or the new normal."
                    ),
                    source=str(series["data_source"]),
                ),
            )
        )
    hits.sort(key=lambda h: -h[0])
    return [f for _, f in hits][:MAX_FINDINGS_PER_RULE]
