import json
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import PermissionDenied
from google.cloud import recommender_v1

from finops_agent.tools import _api, assets, recommender


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("FINOPS_BACKEND", "bigquery")
    monkeypatch.setenv("FINOPS_CUSTOMER_PROJECT_ID", "demo-sandbox-0001")
    monkeypatch.setenv("FINOPS_CUSTOMER_SA_EMAIL", "finops-ro@demo-sandbox-0001.iam.gserviceaccount.com")
    monkeypatch.setenv("FINOPS_BILLING_TABLE", "demo-sandbox-0001.billing.tbl")
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "us-central1-a")
    yield
    _api.set_client("recommender", None)
    _api.set_client("asset", None)


def _rec(cost_units="-50", nanos=0, duration="2592000s"):
    return recommender_v1.Recommendation.from_json(
        json.dumps(
            {
                "name": "x",
                "description": "Idle thing",
                "recommenderSubtype": "STOP_VM",
                "stateInfo": {"state": "ACTIVE"},
                "primaryImpact": {
                    "category": "COST",
                    "costProjection": {
                        "cost": {"currencyCode": "USD", "units": cost_units, "nanos": nanos},
                        "duration": duration,
                    },
                },
                "content": {"overview": {"resourceName": "//compute/x"}},
            }
        )
    )


def test_savings_copied_from_api_projection(env):
    client = MagicMock()
    client.list_recommendations.side_effect = lambda request: [_rec("-50", -500_000_000)]
    _api.set_client("recommender", client)
    out = recommender.list_idle_resources()
    assert out["ok"] is True
    assert len(out["recommendations"]) == 3
    assert out["recommendations"][0]["estimated_monthly_savings"] == 50.5
    assert out["total_estimated_monthly_savings"] == [{"currency": "USD", "amount": 151.5}]
    parent = client.list_recommendations.call_args.kwargs["request"]["parent"]
    assert parent.startswith("projects/demo-sandbox-0001/locations/us-central1-a/recommenders/")


def test_non_monthly_duration_is_not_scaled(env):
    client = MagicMock()
    client.list_recommendations.return_value = [_rec("-50", duration="86400s")]
    _api.set_client("recommender", client)
    out = recommender.list_recommendations("idle_disk")
    r = out["recommendations"][0]
    assert r["estimated_monthly_savings"] is None and r["projected_cost_change"] == -50.0
    assert r["projection_duration_days"] == 1.0


def test_recommender_ids():
    assert recommender.RECOMMENDER_IDS["idle_ip"] == "google.compute.address.IdleResourceRecommender"
    assert recommender.RECOMMENDER_IDS["rightsizing"] == "google.compute.instance.MachineTypeRecommender"


@pytest.mark.parametrize(
    ("args", "code"),
    [(("bogus", ""), "INVALID_PARAM"), (("idle_vm", "Bad Project!"), "INVALID_PARAM")],
)
def test_recommender_validation(env, args, code):
    assert recommender.list_recommendations(*args)["error_code"] == code


def test_requires_locations(env, monkeypatch):
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "")
    assert recommender.list_recommendations("idle_vm")["error_code"] == "NOT_CONFIGURED"


def test_permission_denied_becomes_error_object(env):
    client = MagicMock()
    client.list_recommendations.side_effect = PermissionDenied("nope")
    _api.set_client("recommender", client)
    out = recommender.list_recommendations("idle_vm")
    assert out["ok"] is False and out["error_code"] == "PERMISSION_DENIED"
    assert recommender.list_idle_resources()["ok"] is False


def test_asset_query_and_validation(env):
    client = MagicMock()
    res = MagicMock(asset_type="compute.googleapis.com/Instance", display_name="vm", location="z", state="RUNNING")
    res.name = "//x"
    res.labels = {"env": "dev"}
    client.search_all_resources.return_value = [res]
    _api.set_client("asset", client)
    out = assets.find_resources("compute_instance", label_key="env", label_value="dev")
    assert out["resources"][0]["labels"] == {"env": "dev"}
    req = client.search_all_resources.call_args.kwargs["request"]
    assert req["query"] == "labels.env=dev" and req["scope"] == "projects/demo-sandbox-0001"
    for bad in [{"label_key": "env OR name:x"}, {"label_key": "env", "label_value": "a b"}, {"limit": 500}]:
        assert assets.find_resources("compute_instance", **bad)["error_code"] == "INVALID_PARAM"
    assert assets.find_resources("nope")["error_code"] == "INVALID_PARAM"


@pytest.mark.parametrize(
    ("key", "asset_type"),
    [
        ("gke_cluster", "container.googleapis.com/Cluster"),
        ("cloud_run_service", "run.googleapis.com/Service"),
        ("cloud_function", "cloudfunctions.googleapis.com/Function"),
        ("cloud_function_v1", "cloudfunctions.googleapis.com/CloudFunction"),
    ],
)
def test_asset_types_for_compute_platforms(env, key, asset_type):
    client = MagicMock()
    client.search_all_resources.return_value = []
    _api.set_client("asset", client)
    assert assets.find_resources(key)["ok"] is True
    assert client.search_all_resources.call_args.kwargs["request"]["asset_types"] == [asset_type]


def test_audit_log_masks_project(env, caplog):
    caplog.set_level("INFO", logger="finops.audit")
    client = MagicMock()
    client.list_recommendations.return_value = []
    _api.set_client("recommender", client)
    recommender.list_recommendations("idle_vm")
    assert "demo-sandbox-0001" not in caplog.text and '"tool": "list_recommendations"' in caplog.text
