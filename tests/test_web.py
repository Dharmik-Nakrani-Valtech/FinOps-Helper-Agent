from unittest.mock import MagicMock, patch

import pytest
from chat import agent_client, views
from django.core.cache import cache
from django.test import Client
from google.api_core.exceptions import Forbidden
from google.auth.exceptions import RefreshError

from finops_agent import onboarding
from finops_agent.config import make_settings

ONBOARD = {
    "project_id": "demo-sandbox-0001",
    "sa_email": "finops-ro@demo-sandbox-0001.iam.gserviceaccount.com",
    "billing_table": "demo-sandbox-0001.billing.gcp_billing_export_v1_x",
}


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()


@pytest.fixture
def user(db, django_user_model):
    return django_user_model.objects.create_user("tester", password="pw-for-tests-only")  # noqa: S106


@pytest.fixture
def client(user):
    c = Client(enforce_csrf_checks=True)
    c.force_login(user)
    return c


def _csrf(c):
    c.get("/")  # sets csrftoken cookie and renders the page
    return {"HTTP_X_CSRFTOKEN": c.cookies["csrftoken"].value}


def post(c, url, data):
    return c.post(url, data, content_type="application/json", **_csrf(c))


def test_requires_login(db):
    assert Client().post("/api/chat", {"message": "hi"}, content_type="application/json").status_code in (401, 403)
    assert Client().get("/").status_code == 302


def test_csrf_enforced(client):
    r = client.post("/api/chat", {"message": "hi"}, content_type="application/json")
    assert r.status_code == 403


def test_chat_returns_answer_and_sources(client):
    out = agent_client.Answer(text="Compute is top.", sources=[{"data_source": "BigQuery billing export x"}])
    with patch.object(views.agent_client, "ask", return_value=out) as ask:
        r = post(client, "/api/chat", {"message": "Top 5 cost drivers last month?"})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "answer": "Compute is top.", "sources": out.sources}
    assert ask.call_args.args[3] == "Top 5 cost drivers last month?"


def test_chat_input_limits(client):
    assert post(client, "/api/chat", {"message": "x" * 1001}).status_code == 400
    assert post(client, "/api/chat", {"message": "   "}).status_code == 400
    assert post(client, "/api/chat", {}).status_code == 400


def test_chat_rate_limited(client, settings):
    with patch.object(views.agent_client, "ask", return_value=agent_client.Answer(text="ok")):
        codes = [post(client, "/api/chat", {"message": "hi"}).status_code for _ in range(22)]
    assert codes.count(200) == 20 and codes[-1] == 429


def test_chat_requires_onboarding_when_not_fake(client, monkeypatch):
    monkeypatch.setenv("FINOPS_BACKEND", "bigquery")
    monkeypatch.setenv("FINOPS_CUSTOMER_PROJECT_ID", "demo-sandbox-0001")
    r = post(client, "/api/chat", {"message": "hi"})
    assert r.status_code == 409


@pytest.mark.parametrize(
    "bad",
    [
        {**ONBOARD, "project_id": "BAD ID"},
        {**ONBOARD, "sa_email": "not-an-email"},
        {**ONBOARD, "billing_table": "x; DROP TABLE y"},
        {"project_id": ONBOARD["project_id"]},
    ],
)
def test_onboard_validates_format(client, bad):
    assert post(client, "/api/onboard", bad).status_code == 400


def test_onboard_fake_backend_succeeds_and_stores_no_secrets(client):
    r = post(client, "/api/onboard", ONBOARD)
    assert r.status_code == 200 and r.json()["ok"] is True
    stored = client.session["customer"]
    assert set(stored) == {"project_id", "sa_email", "billing_table"}


def _bq_settings(monkeypatch):
    monkeypatch.setenv("FINOPS_BACKEND", "bigquery")
    return make_settings(ONBOARD["project_id"], ONBOARD["sa_email"], ONBOARD["billing_table"])


def test_connectivity_impersonates_then_dry_runs(monkeypatch):
    s = _bq_settings(monkeypatch)
    bq = MagicMock()
    bq.query.return_value.total_bytes_processed = 4096
    with (
        patch.object(onboarding, "get_impersonated_credentials") as imp,
        patch.object(onboarding, "get_client", return_value=bq),
    ):
        out = onboarding.check_connectivity(s)
    assert out["ok"] is True and out["estimated_bytes_scanned"] == 4096
    imp.return_value.refresh.assert_called_once()
    sql, cfg = bq.query.call_args.args[0], bq.query.call_args.kwargs["job_config"]
    assert cfg.dry_run is True and "usage_start_time >= @start_ts" in sql and cfg.maximum_bytes_billed


def test_connectivity_reports_impersonation_failure(monkeypatch):
    s = _bq_settings(monkeypatch)
    with patch.object(onboarding, "get_impersonated_credentials", side_effect=RefreshError("denied")):
        out = onboarding.check_connectivity(s)
    assert out["ok"] is False and out["step"] == "impersonation"


def test_connectivity_reports_dry_run_failure(monkeypatch):
    s = _bq_settings(monkeypatch)
    bq = MagicMock()
    bq.query.side_effect = Forbidden("no access")
    with (
        patch.object(onboarding, "get_impersonated_credentials"),
        patch.object(onboarding, "get_client", return_value=bq),
    ):
        out = onboarding.check_connectivity(s)
    assert out["ok"] is False and out["step"] == "dry_run_query"


def test_source_extraction():
    src = agent_client._source_from_response(
        {"ok": True, "data_source": "d", "time_range": {"start": "a", "end": "b"}, "rows": []}
    )
    assert src == {"data_source": "d", "time_range": {"start": "a", "end": "b"}}
    assert agent_client._source_from_response({"ok": False, "error_code": "X"}) is None


def test_chat_page_renders_ui(client):
    html = client.get("/").content.decode()
    assert "Demo mode" in html  # fake backend banner
    assert 'name="csrf-token"' in html and "chat/app.js" in html and "chat/app.css" in html
    assert 'data-q="Top 5 cost drivers last month?"' in html


def test_chat_page_hides_banner_for_real_backend(client, monkeypatch):
    monkeypatch.setenv("FINOPS_BACKEND", "bigquery")
    assert "Demo mode" not in client.get("/").content.decode()


def test_static_assets_exist():
    from pathlib import Path

    base = Path(__file__).resolve().parent.parent / "web" / "chat" / "static" / "chat"
    js = (base / "app.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js  # XSS guard
    assert (base / "app.css").exists()


def test_login_page_renders(db):
    html = Client().get("/accounts/login/").content.decode()
    assert "Sign in" in html and "id_username" in html


def test_admin_requires_staff(client, db, django_user_model):
    assert Client().get("/admin/").status_code == 302  # anonymous -> admin login
    assert client.get("/admin/").status_code == 302  # signed-in but not staff
    staff = django_user_model.objects.create_superuser("boss", password="pw-for-tests-only")  # noqa: S106
    c = Client()
    c.force_login(staff)
    assert c.get("/admin/").status_code == 200
    assert c.get("/admin/auth/user/").status_code == 200


def test_recommendations_requires_login(db):
    assert Client().get("/api/recommendations").status_code in (401, 403)


def test_recommendations_fake_backend_merges_idle_and_rightsizing(client, monkeypatch):
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "us-central1-a")
    r = client.get("/api/recommendations")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert {x["recommender_type"] for x in body["recommendations"]} == {
        "idle_vm",
        "idle_disk",
        "idle_ip",
        "rightsizing",
    }
    assert body["total_estimated_monthly_savings"] == [{"currency": "USD", "amount": pytest.approx(72.8)}]
    assert len(body["sources"]) == 2 and body["partial_errors"] == []


def test_recommendations_requires_onboarding_when_not_fake(client, monkeypatch):
    monkeypatch.setenv("FINOPS_BACKEND", "bigquery")
    monkeypatch.setenv("FINOPS_CUSTOMER_PROJECT_ID", "demo-sandbox-0001")
    assert client.get("/api/recommendations").status_code == 409


def test_recommendations_tool_error_is_502(client):
    err = {"ok": False, "error_code": "NOT_CONFIGURED", "message": "Set FINOPS_RECOMMENDER_LOCATIONS"}
    with patch.object(views, "list_idle_resources", return_value=err):
        r = client.get("/api/recommendations")
    assert r.status_code == 502 and "FINOPS_RECOMMENDER_LOCATIONS" in r.json()["message"]


def test_chat_page_has_recommendations_panel(client):
    html = client.get("/").content.decode()
    assert 'id="recs-load"' in html
