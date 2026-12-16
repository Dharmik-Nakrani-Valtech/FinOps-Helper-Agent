"""Month-end forecast: straight-line maths in code, over the Google-client doubles."""

from datetime import date

import pytest

from fakes import installed_fakes
from finops_agent.tools import forecast


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("FINOPS_CUSTOMER_PROJECT_ID", "demo-sandbox-0001")
    monkeypatch.setenv("FINOPS_CUSTOMER_SA_EMAIL", "finops-ro@demo-sandbox-0001.iam.gserviceaccount.com")
    monkeypatch.setenv("FINOPS_BILLING_TABLE", "demo-sandbox-0001.billing.tbl")
    with installed_fakes():
        yield monkeypatch


def _on(env, day):
    env.setattr(forecast, "_today", lambda: day)
    # billing rejects an end date in the future, so pin its clock to the same day
    env.setattr("finops_agent.tools.billing._today", lambda: day)


def test_projection_is_a_range_between_the_recent_and_month_to_date_rates(env):
    _on(env, date(2026, 12, 11))  # 10 complete days, 21 days left including today
    out = forecast.forecast_month_end()
    row = out["rows"][0]
    # The double returns 2180.00 USD net for both windows.
    assert out["ok"] is True and out["month"] == "2026-12" and (out["days_elapsed"], out["days_remaining"]) == (10, 21)
    assert row["month_to_date"] == 2180.0
    assert row["recent_daily_average"] == round(2180 / 7, 2) and row["month_to_date_daily_average"] == 218.0
    assert row["projected_month_end_low"] == pytest.approx(2180 + 218 * 21)  # month-so-far rate
    assert row["projected_month_end_high"] == pytest.approx(2180 + 2180 / 7 * 21)  # last-7-days rate
    assert "6,758.00 to 8,720.00 USD" in row["summary"] and "21 days remaining" in row["summary"]
    assert out["month_to_date_range"] == {"start": "2026-12-01", "end": "2026-12-11"}
    assert out["recent_range"] == {"start": "2026-12-04", "end": "2026-12-11"}
    assert any("not modelled" in a for a in out["assumptions"])


def test_first_day_of_the_month_uses_only_the_recent_rate(env):
    _on(env, date(2026, 12, 1))
    out = forecast.forecast_month_end()
    row = out["rows"][0]
    assert out["days_elapsed"] == 0 and out["days_remaining"] == 31 and out["month_to_date_range"] is None
    assert row["month_to_date"] == 0.0 and row["month_to_date_daily_average"] is None
    assert row["projected_month_end_low"] == row["projected_month_end_high"] == pytest.approx(2180 / 7 * 31, abs=0.01)
    assert any("first day" in a for a in out["assumptions"])


def test_a_failed_billing_call_is_returned_as_the_error(env):
    _on(env, date(2026, 12, 11))
    err = {"ok": False, "error_code": "BIGQUERY_ERROR", "message": "Byte cap exceeded"}
    env.setattr(forecast, "get_cost_summary", lambda *a, **k: err)
    assert forecast.forecast_month_end() == err


def test_no_rows_is_no_data(env):
    _on(env, date(2026, 12, 11))
    env.setattr(
        forecast,
        "get_cost_summary",
        lambda *a, **k: {"ok": True, "rows": [], "truncated": False, "data_source": "x", "bytes_billed": 0},
    )
    out = forecast.forecast_month_end()
    assert out["ok"] is False and out["error_code"] == "NO_DATA"


def test_currencies_stay_separate_and_truncation_is_stated(env):
    _on(env, date(2026, 12, 11))

    def fake(start, end, group_by):
        rows = [
            {"group_key": "a", "currency": "USD", "net_cost": 70.0},
            {"group_key": "b", "currency": "EUR", "net_cost": 7.0},
        ]
        return {"ok": True, "rows": rows, "truncated": True, "data_source": "x", "bytes_billed": 5}

    env.setattr(forecast, "get_cost_summary", fake)
    out = forecast.forecast_month_end()
    assert [r["currency"] for r in out["rows"]] == ["EUR", "USD"] and out["truncated"] is True
    assert out["bytes_billed"] == 10 and any("partial" in a for a in out["assumptions"])
