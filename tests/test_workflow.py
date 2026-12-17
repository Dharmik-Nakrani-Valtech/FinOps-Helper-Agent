"""Finding workflow: status, owner, note and ticket per finding; annotations never hide or change a finding."""

import io
from unittest.mock import patch

import pytest
from chat import views, workflow
from chat.models import FindingState
from chat.roles import ANALYST, ROLE_PERMISSIONS, VIEWER
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client

from fakes import installed_fakes
from finops_agent import notify
from finops_agent.config import use_settings
from finops_agent.tools.checks import run_finops_checks

PROJECT = "demo-sandbox-0001"
URL = "/api/dashboard/finding"


@pytest.fixture(autouse=True)
def _clear_throttle_cache():
    cache.clear()


@pytest.fixture
def env(db, monkeypatch):
    monkeypatch.setenv("FINOPS_DEFAULT_PROJECT_ID", PROJECT)
    monkeypatch.setenv("FINOPS_DEFAULT_SA_EMAIL", f"finops-ro@{PROJECT}.iam.gserviceaccount.com")
    monkeypatch.setenv("FINOPS_DEFAULT_BILLING_TABLE", f"{PROJECT}.billing.tbl")
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "us-central1-a")
    with installed_fakes():
        yield monkeypatch


def _client(django_user_model, name, role):
    user = django_user_model.objects.create_user(name, password="pw-for-tests-only")  # noqa: S106
    user.groups.add(Group.objects.get(name=role))
    c = Client()
    c.force_login(user)
    return c


@pytest.fixture
def analyst(env, django_user_model):
    return _client(django_user_model, "analyst", ANALYST)


def _put(c, body):
    return c.put(URL, body, content_type="application/json")


def _findings(c, group="all"):
    return c.get("/api/dashboard/checks", {"check_group": group}).json()


def _first(c):
    return _findings(c)["findings"][0]


# ---- pure helpers


@pytest.mark.parametrize("url", ["", "https://tickets.example.com/FIN-12", "https://x.example.com/a?b=1#c"])
def test_ticket_url_accepts_https_links_and_blank(url):
    assert workflow.validate_ticket_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://tickets.example.com/1",
        "javascript:alert(1)",
        "https://user:pw@example.com/1",
        "https://example.com/a b",
        "https://example.com/<script>",
        "https:///nohost",
        "https://example.com/" + "a" * 300,
    ],
)
def test_ticket_url_rejects_other_schemes_credentials_and_odd_characters(url):
    with pytest.raises(ValueError):
        workflow.validate_ticket_url(url)


def test_roles_grant_triage_to_analyst_and_administrator_but_not_viewer():
    assert "chat.triage_findings" in ROLE_PERMISSIONS[ANALYST]
    assert "chat.triage_findings" not in ROLE_PERMISSIONS[VIEWER]


# ---- API


def test_findings_carry_a_fingerprint_and_no_workflow_at_first(analyst):
    out = _findings(analyst)
    assert out["findings"] and all(f["fp"] and f["workflow"] is None for f in out["findings"])
    assert out["workflow_summary"]["open"] == len(out["findings"])


def test_a_viewer_can_read_but_not_triage(env, django_user_model):
    viewer = _client(django_user_model, "viewer", VIEWER)
    fp = _first(viewer)["fp"]
    assert _put(viewer, {"fingerprint": fp, "status": "in_progress"}).status_code == 403
    assert FindingState.objects.count() == 0
    assert Client().put(URL, {}, content_type="application/json").status_code in (401, 403)


def test_marking_a_finding_in_progress_is_shown_on_the_next_run_and_counted(analyst):
    f = _first(analyst)
    body = {"fingerprint": f["fp"], "status": "in_progress", "owner": " Platform  team ", "note": "On it",
            "ticket_url": "https://tickets.example.com/FIN-1", "title": f["title"], "resource": f["resource"]}
    r = _put(analyst, body)
    assert r.status_code == 200 and r.json()["workflow"]["owner"] == "Platform team"
    after = _findings(analyst)
    mine = next(x for x in after["findings"] if x["fp"] == f["fp"])
    assert mine["workflow"]["status"] == "in_progress" and mine["workflow"]["updated_by"] == "analyst"
    assert mine["severity"] == f["severity"] and mine["title"] == f["title"]  # the finding itself is unchanged
    assert len(after["findings"]) == len(_findings(analyst)["findings"])  # nothing was hidden
    assert after["workflow_summary"]["in_progress"] == 1


def test_accepting_a_risk_needs_a_reason_and_is_logged(analyst, caplog):
    fp = _first(analyst)["fp"]
    r = _put(analyst, {"fingerprint": fp, "status": "accepted", "note": "  "})
    assert r.status_code == 400 and "reason" in r.json()["message"]
    with caplog.at_level("INFO", logger="finops.web"):
        assert _put(analyst, {"fingerprint": fp, "status": "accepted", "note": "Approved by owner"}).status_code == 200
    assert any("finding workflow" in m and "status=accepted" in m and PROJECT not in m for m in caplog.messages)
    assert FindingState.objects.get(fingerprint=fp).status == "accepted"


def test_open_clears_the_decision(analyst):
    fp = _first(analyst)["fp"]
    _put(analyst, {"fingerprint": fp, "status": "in_progress"})
    assert _put(analyst, {"fingerprint": fp, "status": "open"}).json() == {"ok": True, "workflow": None}
    assert FindingState.objects.count() == 0


@pytest.mark.parametrize(
    "body",
    [
        {"fingerprint": "nope", "status": "fixed"},
        {"fingerprint": "LBL-001:0123456789abcdef", "status": "deleted"},
        {"fingerprint": "LBL-001:0123456789abcdef", "status": "fixed", "ticket_url": "http://x.example.com"},
        {"fingerprint": "LBL-001:0123456789abcdef", "status": "fixed", "note": "x" * 501},
    ],
)
def test_bad_input_is_rejected_and_stores_nothing(analyst, body):
    assert _put(analyst, body).status_code == 400 and FindingState.objects.count() == 0


def test_fixed_but_still_flagged_is_shown_as_still_detected_not_as_resolved(analyst):
    f = _first(analyst)
    _put(analyst, {"fingerprint": f["fp"], "status": "fixed"})
    out = _findings(analyst)
    mine = next(x for x in out["findings"] if x["fp"] == f["fp"])
    assert mine["workflow"]["still_detected"] is True
    assert out["workflow_summary"]["still_detected"] == 1 and out["workflow_summary"]["confirmed_fixed"] == 0


def test_fixed_and_no_longer_flagged_counts_as_confirmed_fixed(analyst):
    FindingState.objects.create(
        project_id=PROJECT, fingerprint="UTIL-001:0123456789abcdef", status="fixed", rule_id="UTIL-001", title="Gone"
    )
    FindingState.objects.create(
        project_id=PROJECT, fingerprint="UTIL-002:0123456789abcdef", status="in_progress", rule_id="UTIL-002", title="G"
    )
    s = _findings(analyst)["workflow_summary"]
    assert s["confirmed_fixed"] == 1 and s["gone"] == 1


def test_a_rule_that_did_not_run_does_not_make_its_findings_look_fixed(analyst):
    FindingState.objects.create(
        project_id=PROJECT, fingerprint="LBL-001:0123456789abcdef", status="fixed", rule_id="LBL-001", title="x"
    )
    result = {"check_group": "all", "findings": [], "skipped": [{"rule_ids": ["LBL-001"]}]}
    assert workflow.annotate(PROJECT, result)["confirmed_fixed"] == 0


def test_a_partial_run_is_annotated_but_has_no_summary(analyst):
    f = _first(analyst)
    _put(analyst, {"fingerprint": f["fp"], "status": "in_progress"})
    out = _findings(analyst, "labels")
    assert out["workflow_summary"] is None
    assert any(x["workflow"] for x in out["findings"])


def test_decisions_are_per_project(analyst):
    fp = _first(analyst)["fp"]
    _put(analyst, {"fingerprint": fp, "status": "in_progress"})
    assert FindingState.objects.get(fingerprint=fp).project_id == PROJECT
    assert workflow.accepted_fingerprints("other-project-0002") == set()
    FindingState.objects.update(project_id="other-project-0002")
    assert all(x["workflow"] is None for x in _findings(analyst)["findings"])


def test_the_time_of_the_last_status_change_only_moves_when_the_status_does(analyst):
    fp = _first(analyst)["fp"]
    _put(analyst, {"fingerprint": fp, "status": "in_progress", "owner": "a"})
    first = FindingState.objects.get(fingerprint=fp).status_changed_at
    _put(analyst, {"fingerprint": fp, "status": "in_progress", "owner": "b"})
    row = FindingState.objects.get(fingerprint=fp)
    assert row.status_changed_at == first and row.owner == "b"
    _put(analyst, {"fingerprint": fp, "status": "fixed"})
    assert FindingState.objects.get(fingerprint=fp).status_changed_at > first


def test_the_label_comes_from_the_stored_run_not_from_the_request(analyst):
    f = _first(analyst)  # a full dashboard run is stored by this request
    _put(analyst, {"fingerprint": f["fp"], "status": "in_progress", "title": "Forged title", "resource": "forged"})
    assert FindingState.objects.get(fingerprint=f["fp"]).title == f["title"]


def test_a_workflow_failure_does_not_break_the_checks_page(analyst):
    with patch.object(workflow.FindingState.objects, "filter", side_effect=RuntimeError("db down")):
        out = _findings(analyst)
    assert out["ok"] and out["findings"] and all(x["workflow"] is None for x in out["findings"])
    assert out["workflow_summary"] is None


def test_the_page_tells_the_script_whether_triage_is_allowed(env, django_user_model):
    assert 'data-triage="1"' in _client(django_user_model, "a", ANALYST).get("/").content.decode()
    assert 'data-triage="0"' in _client(django_user_model, "v", VIEWER).get("/").content.decode()


# ---- notifications skip accepted risks


def test_an_accepted_finding_is_not_announced_but_others_still_are(env):
    with use_settings(views._deployment_connection()):
        findings = run_finops_checks("all")["findings"]
    skip = notify.fingerprint(findings[0])
    FindingState.objects.create(
        project_id=PROJECT, fingerprint=skip, status="accepted", rule_id=skip.split(":")[0], title="t", note="ok"
    )
    env.setenv("FINOPS_NOTIFY_WEBHOOK_URL", "https://hooks.example.com/services/SECRETTOKEN")
    env.setenv("FINOPS_NOTIFY_ALLOWED_HOSTS", "example.com")
    env.setenv("FINOPS_NOTIFY_MIN_SEVERITY", "low")
    out = io.StringIO()
    call_command("notify_findings", stdout=out)
    assert f"{len(findings) - 1} new finding(s)" in out.getvalue()
