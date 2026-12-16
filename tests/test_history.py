"""Check history: what is stored, when, and the new/resolved comparison between runs."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from chat import history, views
from chat.models import CheckRun
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from fakes import installed_fakes

PROJECT = "demo-sandbox-0001"


def _finding(rule="UTIL-001", severity="medium", resource="vm-1", title="Low CPU utilization on VM vm-1"):
    return {"rule_id": rule, "severity": severity, "resource": resource, "title": title}


def _result(findings, group="all", skipped=()):
    skipped_rules = [{"rule_ids": list(skipped), "error_code": "X", "message": "m"}] if skipped else []
    return {"ok": True, "check_group": group, "findings": findings, "skipped": skipped_rules}


def _store(findings, minutes_ago, **kw):
    run = history.record_run(PROJECT, _result(findings, **kw), "dashboard", force=True)
    CheckRun.objects.filter(pk=run.pk).update(ran_at=timezone.now() - timedelta(minutes=minutes_ago))
    return run


@pytest.mark.django_db
def test_only_successful_full_runs_are_stored():
    assert history.record_run(PROJECT, _result([_finding()], group="labels"), "dashboard") is None
    assert history.record_run(PROJECT, {"ok": False, "error_code": "X"}, "dashboard") is None
    assert CheckRun.objects.count() == 0
    run = history.record_run(PROJECT, _result([_finding()]), "dashboard")
    assert run is not None and run.findings[0]["resource"] == "vm-1" and run.findings[0]["fp"].startswith("UTIL-001:")


@pytest.mark.django_db
def test_dashboard_runs_close_together_are_stored_once_but_scheduled_runs_always(monkeypatch):
    monkeypatch.delenv("FINOPS_HISTORY_MIN_MINUTES", raising=False)
    assert history.record_run(PROJECT, _result([]), "dashboard") is not None
    assert history.record_run(PROJECT, _result([]), "dashboard") is None  # within the hour
    assert history.record_run(PROJECT, _result([]), "scheduled", force=True) is not None
    monkeypatch.setenv("FINOPS_HISTORY_MIN_MINUTES", "0")
    assert history.record_run(PROJECT, _result([]), "dashboard") is not None
    monkeypatch.setenv("FINOPS_HISTORY_MIN_MINUTES", "abc")  # invalid: the default applies
    assert history.record_run(PROJECT, _result([]), "dashboard") is None


@pytest.mark.django_db
def test_new_and_resolved_compare_each_run_with_the_one_before():
    _store([_finding(resource="vm-1"), _finding(resource="vm-2")], 300)
    _store([_finding(resource="vm-2"), _finding(resource="vm-3", severity="low")], 200)
    _store([_finding(resource="vm-2")], 100)
    runs = history.summarize(PROJECT)
    assert [(r["total"], r["new"], r["resolved"]) for r in runs] == [(1, 0, 1), (2, 1, 1), (2, None, None)]
    assert runs[1]["counts"] == {"high": 0, "medium": 1, "low": 1}


@pytest.mark.django_db
def test_a_rule_that_could_not_run_neither_resolves_nor_creates_findings():
    _store([_finding(resource="vm-1")], 200)
    _store([], 100, skipped=["UTIL-001"])  # metrics were down: vm-1 is not "resolved"
    _store([_finding(resource="vm-1")], 50)  # and it is not "new" when the data returns
    runs = history.summarize(PROJECT)
    assert [(r["new"], r["resolved"]) for r in runs] == [(0, 0), (0, 0), (None, None)]
    assert runs[1]["skipped_rules"] == ["UTIL-001"]


@pytest.mark.django_db
def test_old_runs_are_pruned_and_other_projects_are_separate(monkeypatch):
    monkeypatch.setattr(history, "MAX_RUNS", 3)
    for i in range(5):
        _store([_finding(resource=f"vm-{i}")], 500 - i * 10)
    history.record_run("other-project-0002", _result([]), "scheduled", force=True)
    assert CheckRun.objects.filter(project_id=PROJECT).count() == 3
    assert CheckRun.objects.filter(project_id="other-project-0002").count() == 1
    assert history.summarize("nobody-0003") == []


@pytest.mark.django_db
def test_recording_failures_never_break_the_caller():
    with patch.object(history.CheckRun.objects, "filter", side_effect=RuntimeError("db down")):
        assert history.record_run(PROJECT, _result([]), "dashboard") is None


# ---- web


@pytest.fixture(autouse=True)
def _clear_throttle_cache():
    cache.clear()  # request throttles are per user id and would carry over between tests


@pytest.fixture
def connected(db, django_user_model, monkeypatch):
    monkeypatch.setenv("FINOPS_DEFAULT_PROJECT_ID", PROJECT)
    monkeypatch.setenv("FINOPS_DEFAULT_SA_EMAIL", f"finops-ro@{PROJECT}.iam.gserviceaccount.com")
    monkeypatch.setenv("FINOPS_DEFAULT_BILLING_TABLE", f"{PROJECT}.billing.tbl")
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "us-central1-a")
    user = django_user_model.objects.create_user("hist", password="pw-for-tests-only")  # noqa: S106
    user.groups.add(Group.objects.get(name="Viewer"))
    c = Client()
    c.force_login(user)
    with installed_fakes():
        yield c


def test_a_full_dashboard_run_is_stored_and_shown_in_history(connected):
    assert connected.get("/api/dashboard/history").json() == {"ok": True, "runs": []}
    assert connected.get("/api/dashboard/checks", {"check_group": "labels"}).status_code == 200  # partial: not stored
    assert connected.get("/api/dashboard/history").json()["runs"] == []
    assert connected.get("/api/dashboard/checks").status_code == 200
    runs = connected.get("/api/dashboard/history").json()["runs"]
    assert len(runs) == 1 and runs[0]["source"] == "dashboard" and runs[0]["total"] == 3
    assert runs[0]["new"] is None  # nothing to compare the first run with


def test_history_needs_login(db):
    assert Client().get("/api/dashboard/history").status_code in (401, 403)


def test_a_history_failure_does_not_break_the_checks_response(connected):
    with patch.object(views.history.CheckRun.objects, "filter", side_effect=RuntimeError("db down")):
        assert connected.get("/api/dashboard/checks").status_code == 200
