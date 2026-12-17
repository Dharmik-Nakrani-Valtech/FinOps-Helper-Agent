"""Budget alerts: a monthly budget compared in code with the month-end forecast range, shown and notified."""

import io
from datetime import date
from unittest.mock import patch

import pytest
from chat.models import Budget, NotifyState
from chat.roles import ADMINISTRATOR, ANALYST
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client

from fakes import installed_fakes
from finops_agent import budget, notify
from finops_agent.tools import forecast

PROJECT = "demo-sandbox-0001"
URL = "/api/budgets"
HOOK = "https://hooks.example.com/services/SECRETTOKEN"


def _forecast(mtd=2180.0, low=6758.0, high=8720.0, currency="USD"):
    row = {"currency": currency, "month_to_date": mtd}
    row |= {"projected_month_end_low": low, "projected_month_end_high": high}
    return {"month": "2026-12", "rows": [row]}


def _status(amount, **kw):
    [e] = budget.evaluate(_forecast(**kw), [{"currency": "USD", "amount": amount}])
    return e["status"]


# ---- pure evaluation


def test_status_follows_the_projected_range():
    assert _status(10000) == "ok"  # the whole range is within the budget
    assert _status(8720) == "ok"  # exactly the high end is still within
    assert _status(8000) == "at_risk"  # low end within, high end above
    assert _status(6758) == "at_risk"  # exactly the low end is not above
    assert _status(6000) == "over"  # even the low end is above
    assert _status(2179.99) == "exceeded"  # already spent more than the budget
    assert _status(2180) == "over"  # spent exactly the budget: not yet exceeded, the projection is over


def test_entries_carry_the_numbers_and_a_plain_sentence():
    [e] = budget.evaluate(_forecast(), [{"currency": "USD", "amount": 8000}])
    assert e["percent_used"] == pytest.approx(27.2, abs=0.1)
    assert e["projected_low"] == 6758.0 and e["projected_high"] == 8720.0
    assert "6,758.00 to 8,720.00 USD straddles the 8,000.00 USD budget" in e["summary"]
    [x] = budget.evaluate(_forecast(), [{"currency": "USD", "amount": 2000}])
    assert "already exceeded" in x["summary"] and "109% used" in x["summary"]


def test_a_budget_in_a_currency_with_no_spend_is_no_data_not_ok():
    [e] = budget.evaluate(_forecast(), [{"currency": "EUR", "amount": 100}])
    assert e["status"] == "no_data" and budget.alerting([e]) == []


def test_only_at_risk_over_and_exceeded_alert_and_keys_are_per_month_and_level():
    entries = [{"currency": "USD", "status": s} for s in ("ok", "at_risk", "over", "exceeded", "no_data")]
    assert [e["status"] for e in budget.alerting(entries)] == ["at_risk", "over", "exceeded"]
    a, b = {"currency": "USD", "status": "over"}, {"currency": "USD", "status": "exceeded"}
    assert budget.alert_key("2026-12", a) == "BUDGET:USD:2026-12:over"
    assert budget.alert_key("2026-12", a) != budget.alert_key("2026-12", b) != budget.alert_key("2027-01", b)


def test_alert_text_has_no_amounts_unless_opted_in():
    entries = budget.alerting(budget.evaluate(_forecast(), [{"currency": "USD", "amount": 8000}]))
    plain = budget.format_alert("demo-***", "2026-12", entries, False)
    assert "USD: projected month end may go above the budget." in plain
    assert "8,000" not in plain and "6,758" not in plain
    assert "8,000.00 USD" in budget.format_alert("demo-***", "2026-12", entries, True)


@pytest.mark.parametrize(
    "raw",
    [
        "x",
        [1],
        [{"currency": "usd1", "amount": 5}],
        [{"currency": "USD", "amount": 0}],
        [{"currency": "USD", "amount": -3}],
        [{"currency": "USD", "amount": True}],
        [{"currency": "USD", "amount": "5"}],
        [{"currency": "USD", "amount": float("nan")}],
        [{"currency": "USD", "amount": 1e12}],
        [{"currency": "USD", "amount": 1}, {"currency": "usd", "amount": 2}],
        [{"currency": c, "amount": 1} for c in ("USD", "EUR", "GBP", "SEK", "NOK", "DKK")],
    ],
)
def test_bad_budgets_are_rejected(raw):
    with pytest.raises(ValueError):
        budget.parse_budgets(raw)


def test_good_budgets_are_normalised():
    assert budget.parse_budgets([{"currency": " usd ", "amount": 1234.567}]) == [{"currency": "USD", "amount": 1234.57}]
    assert budget.parse_budgets([]) == []


# ---- API and forecast card


@pytest.fixture(autouse=True)
def _clear_throttle_cache():
    cache.clear()


@pytest.fixture
def env(db, monkeypatch):
    monkeypatch.setenv("FINOPS_DEFAULT_PROJECT_ID", PROJECT)
    monkeypatch.setenv("FINOPS_DEFAULT_SA_EMAIL", f"finops-ro@{PROJECT}.iam.gserviceaccount.com")
    monkeypatch.setenv("FINOPS_DEFAULT_BILLING_TABLE", f"{PROJECT}.billing.tbl")
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "us-central1-a")
    day = date(2026, 12, 11)  # the fake bills 2180.00 USD for each window: projection 6,758.00 to 8,720.00 USD
    monkeypatch.setattr(forecast, "_today", lambda: day)
    monkeypatch.setattr("finops_agent.tools.billing._today", lambda: day)
    with installed_fakes():
        yield monkeypatch


def _client(django_user_model, name, role):
    user = django_user_model.objects.create_user(name, password="pw-for-tests-only")  # noqa: S106
    user.groups.add(Group.objects.get(name=role))
    c = Client()
    c.force_login(user)
    return c


def _put(c, budgets):
    return c.put(URL, {"budgets": budgets}, content_type="application/json")


def test_an_administrator_saves_budgets_and_the_forecast_shows_the_status(env, django_user_model):
    admin = _client(django_user_model, "adm", ADMINISTRATOR)
    assert admin.get("/api/dashboard/forecast").json()["budgets"] == []
    r = _put(admin, [{"currency": "usd", "amount": 8000}])
    assert r.status_code == 200 and r.json()["budgets"] == [{"currency": "USD", "amount": 8000.0}]
    assert admin.get(URL).json()["budgets"] == [{"currency": "USD", "amount": 8000.0}]
    [b] = admin.get("/api/dashboard/forecast").json()["budgets"]
    assert b["status"] == "at_risk" and b["currency"] == "USD" and b["projected_high"] == 8720.0
    assert Budget.objects.get().updated_by == "adm"


def test_saving_replaces_the_whole_set_and_empty_clears_it(env, django_user_model):
    admin = _client(django_user_model, "adm", ADMINISTRATOR)
    _put(admin, [{"currency": "USD", "amount": 1}, {"currency": "EUR", "amount": 2}])
    _put(admin, [{"currency": "EUR", "amount": 3}])
    assert list(Budget.objects.values_list("currency", "amount")) == [("EUR", 3.0)]
    assert _put(admin, []).json()["budgets"] == [] and Budget.objects.count() == 0


def test_a_bad_save_changes_nothing(env, django_user_model):
    admin = _client(django_user_model, "adm", ADMINISTRATOR)
    _put(admin, [{"currency": "USD", "amount": 5}])
    r = _put(admin, [{"currency": "USD", "amount": 5}, {"currency": "USD", "amount": 6}])
    assert r.status_code == 400 and "twice" in r.json()["message"]
    assert list(Budget.objects.values_list("amount", flat=True)) == [5.0]


def test_analysts_can_read_budgets_but_not_change_them(env, django_user_model):
    analyst = _client(django_user_model, "ana", ANALYST)
    assert analyst.get(URL).json() == {"ok": True, "budgets": []}
    assert _put(analyst, [{"currency": "USD", "amount": 5}]).status_code == 403
    assert Client().get(URL).status_code in (401, 403)


def test_budgets_are_per_project(env, django_user_model):
    Budget.objects.create(project_id="other-project-0002", currency="USD", amount=1.0)
    admin = _client(django_user_model, "adm", ADMINISTRATOR)
    assert admin.get(URL).json()["budgets"] == []


def test_a_budget_failure_does_not_break_the_forecast(env, django_user_model):
    admin = _client(django_user_model, "adm", ADMINISTRATOR)
    with patch.object(Budget.objects, "filter", side_effect=RuntimeError("db down")):
        out = admin.get("/api/dashboard/forecast").json()
    assert out["ok"] and out["budgets"] == []


# ---- scheduled notification


@pytest.fixture
def notifying(env):
    env.setenv("FINOPS_NOTIFY_WEBHOOK_URL", HOOK)
    env.setenv("FINOPS_NOTIFY_ALLOWED_HOSTS", "example.com")
    env.setenv("FINOPS_NOTIFY_MIN_SEVERITY", "high")  # the fake's findings are not high: only the budget speaks
    return env


def _run(*args):
    out = io.StringIO()
    call_command("notify_findings", *args, stdout=out)
    return out.getvalue()


def test_a_budget_alert_is_sent_once_per_level_and_month(notifying):
    Budget.objects.create(project_id=PROJECT, currency="USD", amount=8000.0)
    with patch.object(notify, "post_webhook") as post:
        assert "Sent 0 new finding(s) and 1 budget alert(s)" in _run("--send")
        assert "No new findings" in _run("--send")  # same level, same month: not repeated
        assert post.call_count == 1
        text = post.call_args.args[1]
        assert "1 budget alert(s)" in text and "may go above the budget" in text
        assert "8,000" not in text and "SECRETTOKEN" not in text  # no amounts unless opted in
        Budget.objects.update(amount=6000.0)  # the level rises to "over": a new alert
        assert "1 budget alert(s)" in _run("--send") and post.call_count == 2
    keys = NotifyState.objects.get(project_id=PROJECT).fingerprints
    assert "BUDGET:USD:2026-12:over" in keys and "BUDGET:USD:2026-12:at_risk" not in keys


def test_amounts_appear_only_when_the_deployment_opts_in(notifying):
    notifying.setenv("FINOPS_NOTIFY_INCLUDE_TITLES", "true")
    Budget.objects.create(project_id=PROJECT, currency="USD", amount=8000.0)
    assert "6,758.00 to 8,720.00 USD straddles the 8,000.00 USD budget" in _run()  # dry run prints the message


def test_within_budget_sends_nothing_and_a_dry_run_stores_nothing(notifying):
    Budget.objects.create(project_id=PROJECT, currency="USD", amount=10000.0)
    with patch.object(notify, "post_webhook") as post:
        assert "No new findings" in _run("--send")
    post.assert_not_called()
    Budget.objects.update(amount=8000.0)
    assert "Dry run" in _run()
    assert NotifyState.objects.count() == 0  # a dry run remembers nothing, so the alert is still new later


def test_a_failed_forecast_keeps_the_alerts_already_sent(notifying):
    Budget.objects.create(project_id=PROJECT, currency="USD", amount=8000.0)
    with patch.object(notify, "post_webhook") as post:
        _run("--send")
        err = {"ok": False, "error_code": "BIGQUERY_ERROR", "message": "down"}
        with patch("chat.management.commands.notify_findings.forecast_month_end", return_value=err):
            assert "No new findings" in _run("--send")
        assert "No new findings" in _run("--send")  # the alert was kept, so it is still not new
    assert post.call_count == 1


def test_without_budgets_the_forecast_is_not_even_read(notifying):
    with patch("chat.management.commands.notify_findings.forecast_month_end") as fc:
        _run()
    fc.assert_not_called()
