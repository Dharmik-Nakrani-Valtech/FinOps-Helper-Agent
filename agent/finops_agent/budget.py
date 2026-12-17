"""Budget alerts for the month-end forecast: a monthly budget per currency, compared in code with the forecast range.

The forecast is a straight-line range (low to high), not a prediction, so the status says what that range implies:
- exceeded: spend so far this month is already above the budget;
- over: even the low end of the projection is above the budget;
- at_risk: the high end is above the budget but the low end is not (it depends on which daily rate continues);
- ok: the whole projected range is within the budget.
Nothing here estimates savings or reads anything new; it only compares the forecast tool's numbers with a stored budget.
"""

from __future__ import annotations

import math
import re
from typing import Any

MAX_BUDGETS = 5
MAX_AMOUNT = 1e9
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
ALERT_STATUSES = ("at_risk", "over", "exceeded")
STATUS_RANK = {"no_data": -1, "ok": 0, "at_risk": 1, "over": 2, "exceeded": 3}


def parse_budgets(raw: object) -> list[dict[str, Any]]:
    """Validate a list of {"currency", "amount"}: at most 5, one per currency, amount above 0. Raises ValueError."""
    if not isinstance(raw, list):
        raise ValueError("budgets must be a list")
    if len(raw) > MAX_BUDGETS:
        raise ValueError(f"at most {MAX_BUDGETS} budgets (one per currency)")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("each budget must be an object with a currency and an amount")
        currency, amount = item.get("currency"), item.get("amount")
        if not isinstance(currency, str) or not CURRENCY_RE.match(currency.strip().upper()):
            raise ValueError("currency must be a 3-letter code such as USD")
        currency = currency.strip().upper()
        if currency in seen:
            raise ValueError(f"currency {currency} appears twice")
        if isinstance(amount, bool) or not isinstance(amount, int | float) or math.isnan(amount):
            raise ValueError("amount must be a number")
        if not 0 < amount <= MAX_AMOUNT:
            raise ValueError(f"amount must be above 0 and at most {MAX_AMOUNT:g}")
        seen.add(currency)
        out.append({"currency": currency, "amount": round(float(amount), 2)})
    return out


def _status(budget: float, mtd: float, low: float, high: float) -> str:
    if mtd > budget:
        return "exceeded"
    if low > budget:
        return "over"
    if high > budget:
        return "at_risk"
    return "ok"


def evaluate(forecast: dict[str, Any], budgets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per budget: status plus the numbers and a plain sentence that holds them all."""
    rows = {r["currency"]: r for r in forecast["rows"]}
    out = []
    for b in budgets:
        cur, amount = b["currency"], float(b["amount"])
        row = rows.get(cur)
        if row is None:
            out.append(
                {
                    "currency": cur,
                    "budget": amount,
                    "status": "no_data",
                    "summary": f"{cur}: no spend in {cur} was found to compare with the {amount:,.2f} budget.",
                }
            )
            continue
        mtd, low, high = row["month_to_date"], row["projected_month_end_low"], row["projected_month_end_high"]
        status = _status(amount, mtd, low, high)
        used = mtd / amount * 100
        if status == "exceeded":
            text = (
                f"month to date {mtd:,.2f} {cur} has already exceeded the {amount:,.2f} {cur} budget "
                f"({used:.0f}% used)."
            )
        elif status == "over":
            text = f"projected month end {low:,.2f} to {high:,.2f} {cur} is above the {amount:,.2f} {cur} budget."
        elif status == "at_risk":
            text = (
                f"projected month end {low:,.2f} to {high:,.2f} {cur} straddles the {amount:,.2f} {cur} budget; "
                "it depends on which daily rate continues."
            )
        else:
            text = f"projected month end up to {high:,.2f} {cur} is within the {amount:,.2f} {cur} budget."
        out.append(
            {
                "currency": cur,
                "budget": amount,
                "status": status,
                "month_to_date": mtd,
                "projected_low": low,
                "projected_high": high,
                "percent_used": round(used, 1),
                "summary": f"{cur}: {text}",
            }
        )
    return out


def alert_key(month: str, entry: dict[str, Any]) -> str:
    """Identity of one alert: it is sent once per month for each level a currency reaches."""
    return f"BUDGET:{entry['currency']}:{month}:{entry['status']}"


def alerting(evaluated: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in evaluated if e["status"] in ALERT_STATUSES]


def format_alert(project_label: str, month: str, entries: list[dict[str, Any]], include_amounts: bool) -> str:
    """Plain text for a chat message. Amounts are financial data, so they leave the app only when opted in."""
    lines = [f"FinOps Helper: {len(entries)} budget alert(s) for {project_label}, {month}."]
    for e in sorted(entries, key=lambda x: -STATUS_RANK[x["status"]]):
        if include_amounts:
            lines.append(f"- {e['summary']}")
        else:
            meaning = {
                "exceeded": "month-to-date spend is above the budget",
                "over": "projected month end is above the budget",
                "at_risk": "projected month end may go above the budget",
            }[e["status"]]
            lines.append(f"- {e['currency']}: {meaning}.")
    lines.append("The forecast is a straight-line range, not a prediction. Details: Overview tab, Month-end forecast.")
    return "\n".join(lines)
