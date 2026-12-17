from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from chat import agent_client, views
from chat.models import RuleSettings
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import Client
from google.api_core.exceptions import Forbidden, NotFound
from google.auth.exceptions import RefreshError
from google.genai.errors import ClientError

from fakes import installed_fakes
from finops_agent import onboarding
from finops_agent.config import make_settings
from finops_agent.tools import _api

ONBOARD = {
    "project_id": "demo-sandbox-0001",
    "sa_email": "finops-ro@demo-sandbox-0001.iam.gserviceaccount.com",
    "billing_table": "demo-sandbox-0001.billing.gcp_billing_export_v1_x",
}
CONNECT_OK = {"ok": True, "step": "dry_run_query", "message": "Impersonation and dry-run query succeeded."}


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()


@pytest.fixture(autouse=True)
def _fake_gcp():
    """Synthetic Google clients injected at the client seam; nothing in the product knows about them."""
    with installed_fakes():
        yield


@pytest.fixture
def user(db, django_user_model):
    u = django_user_model.objects.create_user("tester", password="pw-for-tests-only")  # noqa: S106
    u.groups.add(Group.objects.get(name="Administrator"))  # every feature, but not a superuser
    return u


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


@pytest.fixture
def connected(client, monkeypatch):
    """A signed-in client that has already connected a (mocked) customer project."""
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "us-central1-a")
    with patch.object(views, "check_connectivity", return_value=CONNECT_OK):
        assert post(client, "/api/onboard", ONBOARD).status_code == 200
    return client


def test_requires_login(db):
    assert Client().post("/api/chat", {"message": "hi"}, content_type="application/json").status_code in (401, 403)
    assert Client().get("/").status_code == 302


def test_csrf_enforced(client):
    r = client.post("/api/chat", {"message": "hi"}, content_type="application/json")
    assert r.status_code == 403


def test_chat_returns_answer_and_sources(connected):
    out = agent_client.Answer(text="Compute is top.", sources=[{"data_source": "BigQuery billing export x"}])
    with patch.object(views.agent_client, "ask", return_value=out) as ask:
        r = post(connected, "/api/chat", {"message": "Top 5 cost drivers last month?"})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "answer": "Compute is top.", "sources": out.sources, "agent": None}
    assert ask.call_args.args[3] == "Top 5 cost drivers last month?"


def test_chat_reports_which_specialist_answered(connected):
    out = agent_client.Answer(text="Idle disk found.", agent="optimization_advisor")
    with patch.object(views.agent_client, "ask", return_value=out):
        body = post(connected, "/api/chat", {"message": "idle disks?"}).json()
    assert body["agent"] == "optimization_advisor"


def _chat_with_error(connected, exc, monkeypatch=None):
    with patch.object(views.agent_client, "ask", side_effect=exc):
        return post(connected, "/api/chat", {"message": "hi"})


def _client_error(code, status):
    return ClientError(code, {"error": {"code": code, "message": "details", "status": status}})


def test_chat_model_not_found_names_the_model_and_the_fix(connected, monkeypatch):
    monkeypatch.setenv("FINOPS_MODEL", "gemini-test-model")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "europe-west1")
    r = _chat_with_error(connected, _client_error(404, "NOT_FOUND"))
    msg = r.json()["message"]
    assert r.status_code == 502 and r.json()["ok"] is False
    assert "gemini-test-model" in msg and "europe-west1" in msg and "-Model" in msg and "check_model.ps1" in msg


def test_chat_model_access_denied_points_at_the_role(connected):
    msg = _chat_with_error(connected, _client_error(403, "PERMISSION_DENIED")).json()["message"]
    assert "roles/aiplatform.user" in msg


def test_chat_model_rate_limit_says_try_again(connected):
    msg = _chat_with_error(connected, _client_error(429, "RESOURCE_EXHAUSTED")).json()["message"]
    assert "rate limited" in msg


def test_chat_other_failures_stay_generic_and_leak_nothing(connected):
    msg = _chat_with_error(connected, RuntimeError("secret detail demo-sandbox-0001")).json()["message"]
    assert msg == "The agent failed to answer. Try again."


def test_chat_failure_logs_only_type_and_code(connected, caplog):
    caplog.set_level("ERROR", logger="finops.web")
    _chat_with_error(connected, _client_error(404, "NOT_FOUND"))
    assert "ClientError" in caplog.text and "404" in caplog.text and "details" not in caplog.text


def test_chat_input_limits(client):
    assert post(client, "/api/chat", {"message": "x" * 1001}).status_code == 400
    assert post(client, "/api/chat", {"message": "   "}).status_code == 400
    assert post(client, "/api/chat", {}).status_code == 400


def test_chat_rate_limited(connected, settings):
    with patch.object(views.agent_client, "ask", return_value=agent_client.Answer(text="ok")):
        codes = [post(connected, "/api/chat", {"message": "hi"}).status_code for _ in range(22)]
    assert codes.count(200) == 20 and codes[-1] == 429


def test_chat_requires_onboarding(client):
    assert post(client, "/api/chat", {"message": "hi"}).status_code == 409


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


def test_onboard_stores_only_non_secret_config(client):
    with patch.object(views, "check_connectivity", return_value=CONNECT_OK):
        r = post(client, "/api/onboard", ONBOARD)
    assert r.status_code == 200 and r.json()["ok"] is True
    stored = client.session["customer"]
    assert set(stored) == {"project_id", "sa_email", "billing_table"}


def test_onboard_failure_is_422_and_stores_nothing(client):
    fail = {"ok": False, "step": "impersonation", "message": "Could not impersonate."}
    with patch.object(views, "check_connectivity", return_value=fail):
        r = post(client, "/api/onboard", ONBOARD)
    assert r.status_code == 422 and "customer" not in client.session


def _settings():
    return make_settings(ONBOARD["project_id"], ONBOARD["sa_email"], ONBOARD["billing_table"])


def test_connectivity_impersonates_then_dry_runs():
    s = _settings()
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


def test_connectivity_reports_impersonation_failure():
    s = _settings()
    with patch.object(onboarding, "get_impersonated_credentials", side_effect=RefreshError("denied")):
        out = onboarding.check_connectivity(s)
    assert out["ok"] is False and out["step"] == "impersonation"


def test_connectivity_reports_dry_run_failure():
    s = _settings()
    bq = MagicMock()
    bq.query.side_effect = Forbidden("no access")
    with (
        patch.object(onboarding, "get_impersonated_credentials"),
        patch.object(onboarding, "get_client", return_value=bq),
    ):
        out = onboarding.check_connectivity(s)
    assert out["ok"] is False and out["step"] == "dry_run_query"


def _dry_run_failure(exc):
    bq = MagicMock()
    bq.query.side_effect = exc
    with (
        patch.object(onboarding, "get_impersonated_credentials"),
        patch.object(onboarding, "get_client", return_value=bq),
    ):
        return onboarding.check_connectivity(_settings())


def test_dry_run_not_found_says_so_and_includes_googles_reason():
    out = _dry_run_failure(NotFound("Not found: Table p:d.t was not found in location EU" + chr(10) + "extra detail"))
    assert out["ok"] is False and out["step"] == "dry_run_query"
    assert "not found" in out["message"].lower() and "was not found in location EU" in out["message"]
    assert "extra detail" not in out["message"]  # only the first line


def test_dry_run_forbidden_names_the_roles_and_includes_googles_reason():
    out = _dry_run_failure(Forbidden("Access Denied: Permission bigquery.tables.getData denied"))
    assert "Access denied" in out["message"] and "bigquery.dataViewer" in out["message"]
    assert "bigquery.tables.getData denied" in out["message"]


def test_dry_run_reason_is_capped():
    out = _dry_run_failure(NotFound("x" * 1000))
    assert len(out["message"]) < 600


def test_source_extraction():
    src = agent_client._source_from_response(
        {"ok": True, "data_source": "d", "time_range": {"start": "a", "end": "b"}, "rows": []}
    )
    assert src == {"data_source": "d", "time_range": {"start": "a", "end": "b"}}
    assert agent_client._source_from_response({"ok": False, "error_code": "X"}) is None


def test_chat_page_renders_ui(client):
    html = client.get("/").content.decode()
    assert 'name="csrf-token"' in html and "chat/app.js" in html and "chat/app.css" in html
    assert 'data-q="Top 5 cost drivers last month?"' in html
    assert "fake" not in html.lower() and "demo" not in html.lower()


def test_page_has_dashboard_tabs(connected):
    html = connected.get("/").content.decode()
    assert "FinOps Dashboard" in html
    for tab in ("overview", "recs", "checks", "resources", "metrics", "chat", "connection"):
        assert f'data-tab="{tab}"' in html and f'id="tab-{tab}"' in html
    assert 'data-start="overview"' in html


def test_resources_tab_has_type_filter_and_paging(connected):
    html = connected.get("/").content.decode()
    for element_id in ("inv-type", "inv-filter", "inv-clear", "inv-table", "inv-pager"):
        assert f'id="{element_id}"' in html


def test_page_starts_on_connection_tab_until_onboarded(client):
    assert 'data-start="connection"' in client.get("/").content.decode()


# ---- recommendations


def test_recommendations_requires_login(db):
    assert Client().get("/api/recommendations").status_code in (401, 403)


def test_recommendations_merges_idle_and_rightsizing(connected):
    r = connected.get("/api/recommendations")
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
    assert len(body["sources"]) == 1 and body["partial_errors"] == []


def test_recommendations_requires_onboarding(client):
    assert client.get("/api/recommendations").status_code == 409


def test_recommendations_tool_error_is_502(connected):
    err = {"ok": False, "error_code": "NOT_CONFIGURED", "message": "Set FINOPS_RECOMMENDER_LOCATIONS"}
    with patch.object(views, "list_all_recommendations", return_value=err):
        r = connected.get("/api/recommendations")
    assert r.status_code == 502 and "FINOPS_RECOMMENDER_LOCATIONS" in r.json()["message"]


def test_chat_page_has_recommendations_panel(client):
    assert 'id="recs-load"' in client.get("/").content.decode()


# ---- dashboard


def test_dashboard_requires_login(db):
    for path in ("spend", "trend", "resources", "inventory", "metrics", "checks"):
        assert Client().get(f"/api/dashboard/{path}").status_code in (401, 403)


def test_dashboard_spend_has_totals(connected):
    r = connected.get("/api/dashboard/spend", {"period": "last_30_days", "group_by": "service", "n": 5})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert [x["group_key"] for x in body["rows"]] == ["Compute Engine", "BigQuery", "Cloud Storage"]
    assert body["totals"] == [
        {
            "currency": "USD",
            "gross": pytest.approx(2300.0),
            "credits": pytest.approx(-120.0),
            "net": pytest.approx(2180.0),
        }
    ]
    assert body["time_range"]["start"] < body["time_range"]["end"]


def test_dashboard_trend_has_totals(connected):
    r = connected.get("/api/dashboard/trend", {"window": "week_over_week", "group_by": "service"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and len(body["rows"]) == 3
    (total,) = body["totals"]
    assert total["currency"] == "USD" and total["change"] == pytest.approx(total["current"] - total["previous"])


def test_dashboard_resources(connected):
    r = connected.get("/api/dashboard/resources", {"asset_type": "gke_cluster", "limit": 5})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["asset_type"] == "container.googleapis.com/Cluster"
    assert len(body["resources"]) == 2


def test_dashboard_inventory_counts_by_type(connected):
    r = connected.get("/api/dashboard/inventory")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["total"] == 6 and body["truncated"] is False
    assert body["by_type"][0] == {"asset_type": "compute.googleapis.com/Instance", "count": 3}
    assert sum(t["count"] for t in body["by_type"]) == body["total"]


def test_dashboard_inventory_limit_truncates(connected):
    body = connected.get("/api/dashboard/inventory", {"limit": 2}).json()
    assert body["total"] == 2 and body["truncated"] is True


def test_dashboard_metrics_cpu(connected):
    r = connected.get("/api/dashboard/metrics", {"metric": "vm_cpu", "days": 7})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["unit"] == "fraction"
    assert [x["name"] for x in body["resources"]] == ["demo-vm-2", "demo-vm-1"]  # highest average first
    vm2 = body["resources"][0]
    assert vm2["average"] == pytest.approx(0.60) and vm2["peak"] == pytest.approx(0.90) and vm2["days_with_data"] == 3


def test_dashboard_metrics_bucket_sums_storage_classes(connected):
    body = connected.get("/api/dashboard/metrics", {"metric": "bucket_size"}).json()
    (bucket,) = body["resources"]
    assert bucket["name"] == "demo-bucket" and bucket["average"] == pytest.approx(1500.0)
    assert body["unit"] == "bytes"


@pytest.mark.parametrize(
    ("path", "query"),
    [
        ("spend", {"period": "forever"}),
        ("spend", {"group_by": "label"}),
        ("spend", {"n": 99}),
        ("trend", {"window": "year_over_year"}),
        ("resources", {"asset_type": "nope"}),
        ("resources", {"limit": 0}),
        ("inventory", {"limit": 501}),
        ("metrics", {"metric": "gpu"}),
        ("metrics", {"days": 15}),
        ("metrics", {"limit": 0}),
    ],
)
def test_dashboard_rejects_bad_params(client, path, query):
    assert client.get(f"/api/dashboard/{path}", query).status_code == 400


def test_dashboard_bad_label_is_400_from_tool(connected):
    r = connected.get("/api/dashboard/resources", {"label_key": "env OR name:x"})
    assert r.status_code == 400 and r.json()["error_code"] == "INVALID_PARAM"


def test_dashboard_requires_onboarding(client):
    for path in ("spend", "trend", "resources", "inventory", "metrics", "checks"):
        assert client.get(f"/api/dashboard/{path}").status_code == 409


def test_dashboard_tool_errors_map_to_status(connected):
    err = {"ok": False, "error_code": "BIGQUERY_ERROR", "message": "Byte cap exceeded"}
    with patch.object(views, "get_top_cost_drivers", return_value=err):
        r = connected.get("/api/dashboard/spend")
    assert r.status_code == 502 and r.json()["message"] == "Byte cap exceeded"
    nodata = {"ok": False, "error_code": "NO_DATA", "message": "no complete days"}
    with patch.object(views, "get_top_cost_drivers", return_value=nodata):
        r = connected.get("/api/dashboard/spend")
    assert r.status_code == 200 and r.json()["ok"] is False


def test_dashboard_uses_no_llm(connected):
    with patch.object(views.agent_client, "ask") as ask:
        for path in ("spend", "trend", "inventory", "metrics", "checks"):
            connected.get(f"/api/dashboard/{path}")
    ask.assert_not_called()


def test_checks_endpoint_returns_findings_with_severity_counts(connected):
    r = connected.get("/api/dashboard/checks", {"check_group": "labels"})
    body = r.json()
    assert r.status_code == 200 and body["ok"] is True and body["check_group"] == "labels"
    # The synthetic inventory has only env/team labels, so three resource types lack the required labels.
    assert [f["rule_id"] for f in body["findings"]] == ["LBL-001"] * 3
    assert body["counts"] == {"high": 0, "medium": 0, "low": 3}
    assert body["rules_run"] == ["LBL-001", "LBL-002"] and body["skipped"] == []
    assert body["thresholds"]["required_labels"] == ["environment", "owner", "cost-center"]
    assert "Cloud Asset Inventory" in body["data_source"]


def test_checks_default_group_is_all_and_a_clean_run_has_no_findings(connected, monkeypatch):
    monkeypatch.setenv("FINOPS_REQUIRED_LABELS", "")  # nothing required, so the label rules cannot flag anything
    body = connected.get("/api/dashboard/checks").json()
    assert body["check_group"] == "all" and body["findings"] == []
    assert body["counts"] == {"high": 0, "medium": 0, "low": 0}


def test_checks_rejects_an_unknown_group(connected):
    assert connected.get("/api/dashboard/checks", {"check_group": "everything"}).status_code == 400


def test_checks_tool_error_maps_to_502(connected):
    err = {"ok": False, "error_code": "INVALID_CONFIG", "message": "FINOPS_SPIKE_PCT must be a number"}
    with patch.object(views, "run_finops_checks", return_value=err):
        r = connected.get("/api/dashboard/checks")
    assert r.status_code == 502 and "FINOPS_SPIKE_PCT" in r.json()["message"]


def test_checks_has_its_own_stricter_rate_limit(connected):
    codes = [connected.get("/api/dashboard/checks", {"check_group": "spend"}).status_code for _ in range(7)]
    assert codes.count(200) == 6 and codes[-1] == 429  # default 6/min
    assert connected.get("/api/dashboard/spend").status_code == 200  # other dashboard data is unaffected


def test_checks_panel_has_its_controls(connected):
    html = connected.get("/").content.decode()
    for element_id in ("checks-group", "checks-severity", "checks-load", "checks-table", "checks-details"):
        assert f'id="{element_id}"' in html


def test_recommendations_work_with_no_configured_locations_through_discovery(connected, monkeypatch):
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "")  # nothing configured: taken from the project's resources
    body = connected.get("/api/recommendations").json()
    assert body["ok"] is True
    kinds = {x["recommender_type"] for x in body["recommendations"]}
    assert kinds == {"idle_vm", "idle_disk", "idle_ip", "rightsizing"}


def test_empty_recommendations_explain_why_and_show_what_the_project_contains(connected, monkeypatch):
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "")

    def search(request):
        if request.get("asset_types"):  # the location discovery: no VMs, disks or addresses
            return []
        rows = []
        for asset_type, n in (("run.googleapis.com/Service", 2), ("bigquery.googleapis.com/Dataset", 1)):
            for i in range(n):
                row = MagicMock(asset_type=asset_type, display_name=f"x{i}", location="europe-west1", state="ACTIVE")
                row.name = f"//x/{asset_type}/{i}"
                row.labels = {}
                rows.append(row)
        return rows

    asset = MagicMock()
    asset.search_all_resources.side_effect = lambda request: search(request)
    _api.set_client("asset", asset)
    body = connected.get("/api/recommendations").json()
    assert body["ok"] is True and body["recommendations"] == []
    assert body["total_estimated_monthly_savings"] == [] and body["partial_errors"] == []
    joined = " ".join(body["notes"])
    assert "No Compute Engine VMs, disks or IP addresses were found" in joined
    assert "2 run / Service" in joined and "1 bigquery / Dataset" in joined


def test_recommendations_have_no_notes_when_there_are_results(connected):
    assert connected.get("/api/recommendations").json()["notes"] == []


def test_recommendations_endpoint_reports_what_each_recommender_did(connected):
    body = connected.get("/api/recommendations").json()
    by_id = {r["recommender_id"]: r for r in body["recommenders"]}
    assert by_id["google.compute.disk.IdleResourceRecommender"]["status"] == "ok"
    assert by_id["google.compute.disk.IdleResourceRecommender"]["count"] == 1
    assert by_id["google.cloudsql.instance.IdleRecommender"]["status"] == "not_applicable"
    assert len(body["recommenders"]) == 13 and body["truncated"] is False
    rows = body["recommendations"]
    assert all(r["recommender_label"] for r in rows)
    savings = [r["estimated_monthly_savings"] for r in rows]
    assert savings == sorted(savings, reverse=True)  # biggest saving first


def test_recommendations_endpoint_tells_which_recommenders_were_not_allowed(connected):
    from google.api_core.exceptions import NotFound, PermissionDenied

    def listing(request):
        rec_id = request["parent"].rsplit("/", 1)[-1]
        if rec_id == "google.cloudsql.instance.IdleRecommender":
            raise PermissionDenied("Permission recommender.cloudsqlInstanceIdleRecommendations.list denied on project")
        raise NotFound("nope")

    client = MagicMock()
    client.list_recommendations.side_effect = listing
    _api.set_client("recommender", client)
    body = connected.get("/api/recommendations").json()
    joined = " ".join(body["notes"])
    assert "lacks permission" in joined and "Unused Cloud SQL instance" in joined
    assert "recommender.cloudsqlInstanceIdleRecommendations.list" in joined  # the permission name is not mangled
    assert "-RecommenderRoles" in joined


def test_the_note_for_missing_permissions_points_at_the_role_finder(connected):
    from google.api_core.exceptions import NotFound, PermissionDenied

    def listing(request):
        if request["parent"].endswith("google.run.service.CostRecommender"):
            raise PermissionDenied("Permission 'recommender.runServiceCostRecommendations.list' denied on resource 'x'")
        raise NotFound("nope")

    client = MagicMock()
    client.list_recommendations.side_effect = listing
    _api.set_client("recommender", client)
    joined = " ".join(connected.get("/api/recommendations").json()["notes"])
    assert "Permission recommender.runServiceCostRecommendations.list denied" in joined
    assert "scripts/find_recommender_roles.ps1" in joined and "-RecommenderRoles" in joined


# ---- executive summary


def test_report_requires_login_and_onboarding(db, client):
    assert Client().get("/api/dashboard/report").status_code in (401, 403)
    assert client.get("/api/dashboard/report").status_code == 409


def test_report_is_markdown_built_from_tool_data(connected):
    r = connected.get("/api/dashboard/report")
    body = r.json()
    assert r.status_code == 200 and body["ok"] is True
    md = body["markdown"]
    assert md.startswith("# FinOps executive summary")
    headings = (
        "## Spend, last 30 days by service",
        "## Rule findings",
        "## Google Recommender",
        "## About this report",
    )
    for heading in headings:
        assert heading in md
    assert "Compute Engine" in md  # from the fake billing export
    assert "demo-sandbox-0001" not in md  # the project ID is masked


def test_report_marks_a_failed_source_instead_of_dropping_it(connected):
    err = {"ok": False, "error_code": "BIGQUERY_ERROR", "message": "Byte cap exceeded"}
    with patch("finops_agent.report.get_cost_trend", return_value=err):
        body = connected.get("/api/dashboard/report").json()
    assert body["unavailable"] == ["trend"]
    assert "Not available: Byte cap exceeded (BIGQUERY_ERROR)" in body["markdown"]


def test_report_uses_no_llm_and_has_its_own_rate_limit(connected):
    with patch.object(views.agent_client, "ask") as ask:
        codes = [connected.get("/api/dashboard/report").status_code for _ in range(5)]
    ask.assert_not_called()
    assert codes.count(200) == 4 and codes[-1] == 429  # default 4/min


# ---- per-project rule settings

RULES_URL = "/api/rule-settings"


def put_rules(c, overrides):
    return c.put(RULES_URL, {"overrides": overrides}, content_type="application/json", **_csrf(c))


def test_rule_settings_start_from_the_deployment_defaults(connected):
    body = connected.get(RULES_URL).json()
    fields = {f["key"]: f for f in body["fields"]}
    assert body["ok"] is True and not any(f["overridden"] for f in fields.values())
    assert fields["spike_pct"]["default"] == 30.0
    assert fields["required_labels"]["default"] == ["environment", "owner", "cost-center"]


def test_saved_settings_change_what_the_checks_flag_for_that_project(connected):
    before = connected.get("/api/dashboard/checks", {"check_group": "labels"}).json()
    assert "owner" in before["thresholds"]["required_labels"]
    r = put_rules(connected, {"required_labels": ["team"], "spike_pct": 12})
    assert r.status_code == 200 and r.json()["ok"] is True
    after = connected.get("/api/dashboard/checks", {"check_group": "labels"}).json()
    assert after["thresholds"]["required_labels"] == ["team"] and after["thresholds"]["spike_pct"] == 12.0
    assert after["findings"] == []  # the synthetic resources all carry a team label
    fields = {f["key"]: f for f in connected.get(RULES_URL).json()["fields"]}
    assert fields["spike_pct"]["overridden"] and fields["spike_pct"]["value"] == 12.0


def test_empty_overrides_go_back_to_the_deployment_defaults(connected):
    put_rules(connected, {"spike_pct": 12})
    assert put_rules(connected, {}).status_code == 200
    body = connected.get("/api/dashboard/checks", {"check_group": "spend"}).json()
    assert body["thresholds"]["spike_pct"] == 30.0


@pytest.mark.parametrize(
    "bad",
    [
        {"nope": 1},
        {"spike_pct": "x"},
        {"spike_pct": -1},
        {"util_days": 30},
        {"util_days": 2.5},
        {"required_labels": "a"},
    ],
)
def test_invalid_rule_settings_are_rejected_and_nothing_is_saved(connected, bad):
    assert put_rules(connected, bad).status_code == 400
    assert not any(f["overridden"] for f in connected.get(RULES_URL).json()["fields"])


def test_a_bad_stored_value_is_ignored_not_trusted(connected):
    RuleSettings.objects.create(project_id="demo-sandbox-0001", overrides={"spike_pct": 99999})
    body = connected.get("/api/dashboard/checks", {"check_group": "spend"}).json()
    assert body["ok"] is True and body["thresholds"]["spike_pct"] == 30.0


def test_rule_settings_need_a_connection_and_login(db, client):
    assert Client().get(RULES_URL).status_code in (401, 403)
    assert client.get(RULES_URL).status_code == 409


# ---- month-end forecast


def test_forecast_endpoint_returns_projection_with_assumptions_and_no_llm(connected):
    with patch.object(views.agent_client, "ask") as ask:
        r = connected.get("/api/dashboard/forecast")
    ask.assert_not_called()
    body = r.json()
    assert r.status_code == 200 and body["ok"] is True
    assert body["rows"][0]["currency"] == "USD" and body["assumptions"]


def test_forecast_requires_login_and_a_connection(db, client):
    assert Client().get("/api/dashboard/forecast").status_code in (401, 403)
    assert client.get("/api/dashboard/forecast").status_code == 409


# ---- voice


def _voice_block() -> str:
    js = (Path(views.__file__).parent / "static/chat/app.js").read_text()
    return js[js.index("/* ---------- voice") : js.index("/* ---------- onboarding")]


def test_chat_page_has_call_controls_hidden_until_the_browser_supports_them(client):
    html = client.get("/").content.decode()
    ids = ("voice-conv", "voice-popup", "voice-mute", "voice-skip", "voice-end", "voice-clock", "voice-phase")
    others = ("speak-toggle", "speak-last", "speak-stop", "voice-select", "voice-rate", "voice-msg", "voice-hint")
    for name in (*ids, *others):
        assert f'id="{name}"' in html
    assert 'id="mic"' not in html and 'id="voice-cancel"' not in html  # one Call button; no review step
    for name in ("voice-conv", "speak-last", "voice-popup"):  # the script shows them when the browser can
        assert html.split(f'id="{name}"')[1].split(">")[0].count("hidden") == 1
    assert "never receives or stores audio" in html and "20 questions or 15 minutes" in html


def test_a_call_is_one_bounded_loop_that_only_asks_what_it_heard():
    voice = _voice_block()
    assert "dictate" not in voice and "fetch(" not in voice and "post(" not in voice and "innerHTML" not in voice
    converse = voice[voice.index("async function converse()") : voice.index("function endConversation()")]
    assert converse.count("ask(") == 1 and "alive()" in converse
    transcript_first = converse.index("const { text, error } = await heard;") < converse.index("await ask(")
    assert transcript_first  # a question is only asked after something was heard
    for phase in ("calling", "listening", "thinking", "speaking"):  # the popup shows every phase
        assert f'setPhase("{phase}"' in converse
    for needle in ("Are you still there?", "tone(HANG_UP", "waitUntilUnmuted"):
        assert needle in converse


def test_the_call_is_bounded_and_always_endable():
    voice = _voice_block()
    for const in ("MAX_VOICE_TURNS = 20", "MAX_CALL_MINUTES = 15", "MAX_SILENCES = 2"):
        assert f"const {const};" in voice
    assert "conv.turns < MAX_VOICE_TURNS" in voice and "MAX_CALL_MINUTES * 60000" in voice
    assert "silences >= MAX_SILENCES" in voice and 'e.key !== "Escape"' in voice
    assert 'endBtn.addEventListener("click", endConversation)' in voice


def test_voice_popup_sits_outside_the_tabs_so_it_stays_visible(client):
    html = client.get("/").content.decode()
    assert html.index('id="voice-popup"') > html.index('id="tab-connection"')
def test_voice_conversation_is_bounded():
    voice = _voice_block()
    assert "const MAX_VOICE_TURNS = 10;" in voice and "const MAX_SILENCES = 2;" in voice
    assert "conv.turns < MAX_VOICE_TURNS" in voice and "silences >= MAX_SILENCES" in voice
    assert 'e.key !== "Escape"' in voice  # Escape always ends or cancels
