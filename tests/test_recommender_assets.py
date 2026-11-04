import json
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import PermissionDenied
from google.cloud import recommender_v1

from finops_agent.tools import _api, assets, recommender


@pytest.fixture
def env(monkeypatch):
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
    parents = [c.kwargs["request"]["parent"] for c in client.list_recommendations.call_args_list]
    prefix = "projects/demo-sandbox-0001/locations/"
    assert prefix + "us-central1-a/recommenders/google.compute.instance.IdleResourceRecommender" in parents
    assert prefix + "us-central1/recommenders/google.compute.address.IdleResourceRecommender" in parents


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


def test_a_project_with_no_compute_resources_gets_an_explained_empty_result(env, monkeypatch):
    """Nothing to analyse is a normal answer, not a configuration error."""
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "")
    assets_client = MagicMock()
    assets_client.search_all_resources.return_value = []
    _api.set_client("asset", assets_client)
    recommender_client = MagicMock()
    _api.set_client("recommender", recommender_client)
    for out in (recommender.list_idle_resources(), recommender.list_recommendations("idle_vm")):
        assert out["ok"] is True and out["recommendations"] == [] and out["locations"] == []
        assert "No Compute Engine VMs, disks or IP addresses were found" in out["note"]
        assert "FINOPS_RECOMMENDER_LOCATIONS" in out["note"]  # still tells how to force specific zones
    recommender_client.list_recommendations.assert_not_called()  # no Google call is made for nothing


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


# ---- which locations each recommender is asked about, and discovery when none are configured

IDLE_VM = "google.compute.instance.IdleResourceRecommender"
IDLE_DISK = "google.compute.disk.IdleResourceRecommender"
IDLE_IP = "google.compute.address.IdleResourceRecommender"
RIGHTSIZING = "google.compute.instance.MachineTypeRecommender"


def parents_called(client):
    return [c.kwargs["request"]["parent"] for c in client.list_recommendations.call_args_list]


def locations_for(parents, rec_id):
    return sorted({p.split("/locations/")[1].split("/")[0] for p in parents if p.endswith("/" + rec_id)})


def recorder():
    client = MagicMock()
    client.list_recommendations.return_value = []
    _api.set_client("recommender", client)
    return client


def asset_client_returning(*locations):
    client = MagicMock()
    rows = []
    for i, loc in enumerate(locations):
        row = MagicMock()
        row.location = loc
        row.name = f"//x/{i}"
        rows.append(row)
    client.search_all_resources.return_value = rows
    _api.set_client("asset", client)
    return client


def test_zonal_types_get_zones_and_ips_get_regions_derived_from_zones(env, monkeypatch):
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "europe-west1-b,europe-west1-c,us-east1-b")
    client = recorder()
    recommender.list_idle_resources()
    recommender.list_recommendations("rightsizing")
    parents = parents_called(client)
    zones = ["europe-west1-b", "europe-west1-c", "us-east1-b"]
    assert locations_for(parents, IDLE_VM) == zones
    assert locations_for(parents, IDLE_DISK) == zones
    assert locations_for(parents, RIGHTSIZING) == zones
    assert locations_for(parents, IDLE_IP) == ["europe-west1", "us-east1"]  # derived and de-duplicated


def test_a_mixed_zone_and_region_list_still_works(env, monkeypatch):
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "europe-west1-b,europe-west1")
    client = recorder()
    recommender.list_idle_resources()
    parents = parents_called(client)
    assert locations_for(parents, IDLE_VM) == ["europe-west1-b"]  # the region is not sent to a zonal recommender
    assert locations_for(parents, IDLE_IP) == ["europe-west1"]


def test_only_regions_configured_asks_only_the_ip_recommender(env, monkeypatch):
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "europe-west1")
    client = recorder()
    out = recommender.list_idle_resources()
    parents = parents_called(client)
    assert out["ok"] is True
    assert locations_for(parents, IDLE_VM) == [] and locations_for(parents, IDLE_DISK) == []
    assert locations_for(parents, IDLE_IP) == ["europe-west1"]


def test_locations_are_discovered_from_the_inventory_when_none_are_configured(env, monkeypatch):
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "")
    assets_client = asset_client_returning("europe-west1-b", "us-east1-c", "us-east1", "europe-west1-b", "global", "")
    client = recorder()
    out = recommender.list_idle_resources()
    assert out["ok"] is True
    request = assets_client.search_all_resources.call_args.kwargs["request"]
    assert request["scope"] == "projects/demo-sandbox-0001"
    assert set(request["asset_types"]) == {
        "compute.googleapis.com/Instance",
        "compute.googleapis.com/Disk",
        "compute.googleapis.com/Address",
    }
    parents = parents_called(client)
    assert locations_for(parents, IDLE_VM) == ["europe-west1-b", "us-east1-c"]  # only real zones; junk ignored
    assert locations_for(parents, IDLE_IP) == ["europe-west1", "us-east1"]  # explicit region + derived, deduplicated
    assert sorted(out["locations"]) == ["europe-west1-b", "us-east1", "us-east1-c"]


def test_configured_locations_never_trigger_discovery(env):
    assets_client = asset_client_returning("europe-west1-b")
    recorder()
    recommender.list_idle_resources()  # the env fixture configures us-central1-a
    assets_client.search_all_resources.assert_not_called()


def test_discovery_is_cached_for_a_few_minutes_and_reset_by_a_new_client(env, monkeypatch):
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "")
    assets_client = asset_client_returning("europe-west1-b")
    recorder()
    recommender.list_idle_resources()
    recommender.list_recommendations("rightsizing")
    assert assets_client.search_all_resources.call_count == 1
    other = asset_client_returning("us-east1-b")  # injecting a client clears the cache
    recommender.list_recommendations("rightsizing")
    assert other.search_all_resources.call_count == 1


def test_discovery_failure_is_reported_not_hidden(env, monkeypatch):
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "")
    failing = MagicMock()
    failing.search_all_resources.side_effect = PermissionDenied("cloudasset.assets.searchAllResources")
    _api.set_client("asset", failing)
    recorder()
    out = recommender.list_idle_resources()
    assert out["ok"] is False and out["error_code"] == "PERMISSION_DENIED"
