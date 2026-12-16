"""Executive summary: a markdown report assembled in code from the read-only tools. No LLM is involved.

Every number is copied from a tool result (spend, trend, rule findings, Recommender savings). Nothing is
estimated here, and a section whose data tool failed says so instead of being left out silently.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from .audit import mask_text
from .config import load_settings
from .tools.billing import get_cost_trend, get_top_cost_drivers
from .tools.checks import run_finops_checks
from .tools.recommender import list_all_recommendations

TOP_N = 5
MAX_TEXT = 200
SPEND_PERIOD = "last_30_days"
TREND_WINDOW = "week_over_week"
_SEVERITIES = ("high", "medium", "low")


def _clean(value: object) -> str:
    """One line of plain text: resource names and evidence come from the customer's project, so never trust them."""
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text[: MAX_TEXT - 1] + "…" if len(text) > MAX_TEXT else text


def _money(amount: float, currency: str) -> str:
    return f"{amount:,.2f} {currency}"


def _signed(amount: float, currency: str) -> str:
    return f"{amount:+,.2f} {currency}"


def _unavailable(title: str, result: dict[str, Any]) -> list[str]:
    msg = _clean(result.get("message", "The data source failed."))
    return [f"## {title}", "", f"Not available: {msg} ({result.get('error_code', 'ERROR')})", ""]


def _spend_section(result: dict[str, Any]) -> list[str]:
    title = "Spend, last 30 days by service"
    if not result.get("ok"):
        return _unavailable(title, result)
    rng = result["time_range"]
    period = f"Period {rng['start']} to {rng['end']} (end exclusive). Net cost = cost + credits."
    lines = [f"## {title}", "", period, ""]
    for currency in sorted({r["currency"] for r in result["rows"]}):
        rows = [r for r in result["rows"] if r["currency"] == currency][:TOP_N]
        for r in rows:
            lines.append(f"- {_clean(r['group_key'])}: {_money(r['net_cost'], currency)}")
    if not result["rows"]:
        lines.append("- No spend rows were returned.")
    if result["truncated"]:
        lines.append("- Only the largest rows are listed; the full total is higher.")
    lines.append("")
    return lines


def _trend_section(result: dict[str, Any]) -> list[str]:
    title = "Change against the previous week"
    if not result.get("ok"):
        return _unavailable(title, result)
    cur, prev = result["current_range"], result["previous_range"]
    lines = [f"## {title}", "", f"Latest {cur['start']} to {cur['end']} against {prev['start']} to {prev['end']}.", ""]
    totals: dict[str, list[float]] = {}
    for r in result["rows"]:
        t = totals.setdefault(r["currency"], [0.0, 0.0])
        t[0] += r["current_cost"]
        t[1] += r["previous_cost"]
    for currency, (now, before) in sorted(totals.items()):
        change = _signed(now - before, currency)
        lines.append(f"- Total: {_money(now, currency)} against {_money(before, currency)} ({change})")
    movers = sorted(result["rows"], key=lambda r: abs(r["change"]), reverse=True)[:TOP_N]
    for r in movers:
        pct = "" if r["change_pct"] is None else f", {r['change_pct']:+.1f}%"
        lines.append(f"- {_clean(r['group_key'])}: {_signed(r['change'], r['currency'])}{pct}")
    if not result["rows"]:
        lines.append("- No change data was returned.")
    if result["truncated"]:
        lines.append("- Only the largest movers are listed; the totals cover those rows only.")
    lines.append("")
    return lines


def _findings_section(result: dict[str, Any]) -> list[str]:
    title = "Rule findings"
    if not result.get("ok"):
        return _unavailable(title, result)
    counts = {s: sum(1 for f in result["findings"] if f["severity"] == s) for s in _SEVERITIES}
    lines = [
        f"## {title}",
        "",
        f"{counts['high']} high, {counts['medium']} medium, {counts['low']} low "
        f"from {len(result['rules_run'])} rule(s): {', '.join(result['rules_run']) or 'none'}.",
        "",
    ]
    ranked = sorted(result["findings"], key=lambda f: _SEVERITIES.index(f["severity"]))[:TOP_N]
    for f in ranked:
        where = f" ({_clean(f['resource'])})" if f["resource"] else ""
        action = _clean(f["recommended_action"])
        lines.append(f"- [{f['severity']}] {f['rule_id']}: {_clean(f['title'])}{where}. {action}")
    if len(result["findings"]) > len(ranked):
        lines.append(f"- {len(result['findings']) - len(ranked)} more finding(s) are in the Checks tab.")
    for s in result["skipped"]:
        lines.append(f"- Not checked ({', '.join(s['rule_ids'])}): {_clean(s['message'])}")
    lines.append("")
    return lines


def _recommendations_section(result: dict[str, Any]) -> list[str]:
    title = "Google Recommender"
    if not result.get("ok"):
        return _unavailable(title, result)
    recs = result["recommendations"]
    summary = f"{len(recs)} active recommendation(s), {result['unquantified_count']} without a cost projection."
    lines = [f"## {title}", "", summary]
    for total in result["total_estimated_monthly_savings"]:
        lines.append(
            f"Estimated monthly savings as reported by the API: {_money(total['amount'], total['currency'])}."
        )
    lines.append("")
    quantified = [r for r in recs if r["estimated_monthly_savings"] is not None][:TOP_N]
    for r in quantified:
        lines.append(
            f"- {_clean(r['description'])}: {_money(r['estimated_monthly_savings'], r['currency'] or '')} per month"
        )
    if result["truncated"]:
        lines.append("- The list was truncated; more recommendations exist.")
    for w in result["warnings"]:
        lines.append(f"- Note: {_clean(w)}")
    lines.append("")
    return lines


def build_executive_summary() -> dict[str, Any]:
    """Assemble the summary from four read-only data sources. A failed source becomes a 'Not available' section."""
    settings = load_settings()
    spend = get_top_cost_drivers(SPEND_PERIOD, TOP_N * 2, "service")
    trend = get_cost_trend("service", TREND_WINDOW)
    checks = run_finops_checks("all")
    recs = list_all_recommendations()

    generated = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# FinOps executive summary",
        "",
        f"Project: {mask_text(settings.customer_project_id)}. Generated {generated}.",
        "",
    ]
    lines += _spend_section(spend)
    lines += _trend_section(trend)
    lines += _findings_section(checks)
    lines += _recommendations_section(recs)
    lines += [
        "## About this report",
        "",
        "- Figures are read from the billing export, Cloud Asset Inventory, Cloud Monitoring and the Recommender API.",
        "- Findings are rule-based indicators to review with the resource owner, not savings estimates.",
        "- Savings appear only where the Recommender API supplied a projection.",
        "- Amounts are never summed across currencies.",
        "",
    ]
    results = {"spend": spend, "trend": trend, "checks": checks, "recommendations": recs}
    sources = [r["data_source"] for r in results.values() if r.get("ok")]
    unavailable = [name for name, r in results.items() if not r.get("ok")]
    return {
        "ok": True,
        "markdown": "\n".join(lines),
        "generated_at": generated,
        "sources": sources,
        "unavailable": unavailable,
    }
