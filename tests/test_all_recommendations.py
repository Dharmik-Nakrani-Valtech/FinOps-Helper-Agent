"""list_all_recommendations: every recommender, tolerant of what does not apply, ACTIVE only, sorted, cached."""

import json
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import InvalidArgument, NotFound, PermissionDenied, ServiceUnavailable
from google.cloud import recommender_v1

from finops_agent.tools import _api, recommender

SQL_IDLE = "google.cloudsql.instance.IdleRecommender"
RUN_COST = "google.run.service.CostRecommender"
DISK_IDLE = "google.compute.disk.IdleResourceRecommender"
IP_IDLE = "google.compute.address.IdleResourceRecommender"


def rec(
    description,
    *,
    state="ACTIVE",
    units="-10",
    duration="2592000s",
    category="COST",
    target=None,
    priority=None,
    name="r",
):
    doc = {
        "name": name,
        "description": description,
        "recommenderSubtype": "SUBTYPE",
        "stateInfo": {"state": state},
        "primaryImpact": {"category": category},
    }
    if units is not None:
        doc["primaryImpact"]["costProjection"] = {"cost": {"currencyCode": "USD", "units": units}, "duration": duration}
    if target:
        doc["targetResources"] = [target]
    if priority:
        doc["priority"] = priority
    return recommender_v1.Recommendation.from_json(json.dumps(doc))


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("FINOPS_CUSTOMER_PROJECT_ID", "demo-sandbox-0001")
    monkeypatch.setenv("FINOPS_CUSTOMER_SA_EMAIL", "finops-ro@demo-sandbox-0001.iam.gserviceaccount.com")
    monkeypatch.setenv("FINOPS_BILLING_TABLE", "demo-sandbox-0001.billing.tbl")
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "europe-west1-b,europe-west1-c")
    yield
    _api.set_client("recommender", None)
    _api.set_client("asset", None)


def by_parent(table):
    """A recommender client answering by (recommender id, location); anything else is 'not found'."""
    calls = []

    def listing(request):
        parent = request["parent"]
        calls.append(parent)
        rec_id = parent.rsplit("/", 1)[-1]
        loc = parent.split("/locations/")[1].split("/")[0]
        result = table.get((rec_id, loc))
        if isinstance(result, Exception):
            raise result
        if result is None:
            raise NotFound("not found")
        return result

    client = MagicMock()
    client.list_recommendations.side_effect = listing
    client.calls = calls
    _api.set_client("recommender", client)
    return client


def status_of(out, rec_id):
    return next(r for r in out["recommenders"] if r["recommender_id"] == rec_id)


def test_recommendations_from_several_recommenders_are_combined_and_labelled(env):
    by_parent(
        {
            (DISK_IDLE, "europe-west1-b"): [rec("Delete disk d1", units="-8", target="//compute/disks/d1")],
            (SQL_IDLE, "europe-west1"): [
                rec("Remove db1", units="-30", target="//sqladmin/instances/db1", priority="P2")
            ],
        }
    )
    out = recommender.list_all_recommendations()
    assert out["ok"] is True
    assert [r["description"] for r in out["recommendations"]] == [
        "Remove db1",
        "Delete disk d1",
    ]  # biggest saving first
    sql = out["recommendations"][0]
    assert sql["recommender_label"] == "Unused Cloud SQL instance" and sql["recommender_type"] == SQL_IDLE
    assert (
        sql["resource"] == "//sqladmin/instances/db1" and sql["priority"] == "P2" and sql["location"] == "europe-west1"
    )
    assert out["recommendations"][1]["recommender_type"] == "idle_disk"  # Compute ones keep their short keys
    assert out["total_estimated_monthly_savings"] == [{"currency": "USD", "amount": 38.0}]
    assert status_of(out, SQL_IDLE) == {
        "recommender_id": SQL_IDLE,
        "label": "Unused Cloud SQL instance",
        "status": "ok",
        "locations": ["europe-west1"],
        "count": 1,
        "detail": None,
    }


def test_only_active_recommendations_count(env):
    by_parent(
        {
            (DISK_IDLE, "europe-west1-b"): [
                rec("keep", units="-5"),
                rec("dismissed", state="DISMISSED", units="-100"),
                rec("done", state="SUCCEEDED", units="-100"),
                rec("failed", state="FAILED", units="-100"),
                rec("claimed", state="CLAIMED", units="-100"),
            ]
        }
    )
    out = recommender.list_all_recommendations()
    assert [r["description"] for r in out["recommendations"]] == ["keep"]
    assert out["total_estimated_monthly_savings"] == [{"currency": "USD", "amount": 5.0}]
    assert status_of(out, DISK_IDLE)["count"] == 1


def test_non_cost_recommendations_are_listed_without_a_savings_figure(env):
    by_parent({(RUN_COST, "global"): [rec("Tighten IAM", category="SECURITY", units=None)]})
    out = recommender.list_all_recommendations()
    (row,) = out["recommendations"]
    assert row["impact_category"] == "SECURITY" and row["estimated_monthly_savings"] is None
    assert out["unquantified_count"] == 1 and out["total_estimated_monthly_savings"] == []


def test_non_monthly_projection_is_not_scaled_into_a_monthly_saving(env):
    by_parent({(DISK_IDLE, "europe-west1-b"): [rec("daily", units="-50", duration="86400s")]})
    (row,) = recommender.list_all_recommendations()["recommendations"]
    assert row["estimated_monthly_savings"] is None and row["projected_cost_change"] == -50.0


def test_one_bad_location_does_not_drop_the_good_ones(env):
    by_parent(
        {
            (DISK_IDLE, "europe-west1-b"): InvalidArgument("invalid location"),
            (DISK_IDLE, "europe-west1-c"): [rec("from zone c", units="-3")],
        }
    )
    out = recommender.list_all_recommendations()
    assert [r["description"] for r in out["recommendations"]] == ["from zone c"]
    assert status_of(out, DISK_IDLE)["status"] == "ok" and status_of(out, DISK_IDLE)["locations"] == ["europe-west1-c"]


def test_a_recommender_that_does_not_apply_is_reported_not_failed(env):
    by_parent({})  # every recommender and location is "not found"
    out = recommender.list_all_recommendations()
    assert out["ok"] is True and out["recommendations"] == []
    assert {r["status"] for r in out["recommenders"]} == {"not_applicable"}
    assert len(out["recommenders"]) == len(recommender.CANDIDATES) == 13


def test_a_missing_permission_is_reported_with_googles_permission_name(env):
    by_parent(
        {
            (SQL_IDLE, "global"): PermissionDenied(
                "Permission recommender.cloudsqlInstanceIdleRecommendations.list denied"
            ),
            (DISK_IDLE, "europe-west1-b"): [rec("still shown", units="-1")],
        }
    )
    out = recommender.list_all_recommendations()
    sql = status_of(out, SQL_IDLE)
    assert sql["status"] == "no_permission" and "recommender.cloudsqlInstanceIdleRecommendations.list" in sql["detail"]
    assert [r["description"] for r in out["recommendations"]] == ["still shown"]  # others are unaffected


def test_other_api_errors_are_contained_per_recommender(env):
    by_parent(
        {(RUN_COST, "global"): ServiceUnavailable("backend unavailable"), (DISK_IDLE, "europe-west1-b"): [rec("ok")]}
    )
    out = recommender.list_all_recommendations()
    assert status_of(out, RUN_COST)["status"] == "error" and "backend unavailable" in status_of(out, RUN_COST)["detail"]
    assert len(out["recommendations"]) == 1


def test_unexpected_exceptions_never_escape_the_worker_threads(env):
    client = MagicMock()
    client.list_recommendations.side_effect = RuntimeError("boom")
    _api.set_client("recommender", client)
    out = recommender.list_all_recommendations()
    assert out["ok"] is True and {r["status"] for r in out["recommenders"]} == {"error"}
    assert status_of(out, DISK_IDLE)["detail"] == "RuntimeError"


def test_compute_recommenders_get_their_location_kind_and_others_get_regions_not_zones(env):
    client = by_parent({})
    recommender.list_all_recommendations()
    parents = client.calls

    def locs(rec_id):
        return sorted({p.split("/locations/")[1].split("/")[0] for p in parents if p.endswith("/" + rec_id)})

    assert locs(DISK_IDLE) == ["europe-west1-b", "europe-west1-c"]  # zonal: zones
    assert locs(IP_IDLE) == ["europe-west1"]  # regional: derived, deduplicated
    assert locs(SQL_IDLE) == ["europe-west1", "global"]  # unknown kind: global and regions, no zones
    assert not any(loc.endswith(("-b", "-c")) for loc in locs(RUN_COST))


def test_locations_come_from_the_whole_inventory_when_none_are_configured(env, monkeypatch):
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "")
    rows = []
    for asset_type, loc in (
        ("run.googleapis.com/Service", "us-east1"),
        ("bigquery.googleapis.com/Dataset", "EU"),
        ("compute.googleapis.com/Disk", "asia-south1-a"),
        ("storage.googleapis.com/Bucket", "bad location!"),
    ):
        row = MagicMock(asset_type=asset_type, location=loc)
        rows.append(row)
    assets = MagicMock()
    assets.search_all_resources.return_value = rows
    _api.set_client("asset", assets)
    client = by_parent({})
    out = recommender.list_all_recommendations()
    request = assets.search_all_resources.call_args.kwargs["request"]
    assert request["scope"] == "projects/demo-sandbox-0001" and "asset_types" not in request  # the WHOLE inventory
    assert out["compute_resources_found"] is True
    parents = client.calls
    assert any("/locations/eu/recommenders/" + SQL_IDLE in p for p in parents)  # multi-region, lowercased
    assert any("/locations/us-east1/recommenders/" + SQL_IDLE in p for p in parents)
    assert any(
        "/locations/asia-south1-a/recommenders/" + DISK_IDLE in p for p in parents
    )  # compute zone for a zonal one
    assert not any("bad%20location" in p or "bad location" in p for p in parents)


def test_no_compute_resources_is_flagged(env, monkeypatch):
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "")
    row = MagicMock(asset_type="run.googleapis.com/Service", location="europe-west1")
    assets = MagicMock()
    assets.search_all_resources.return_value = [row]
    _api.set_client("asset", assets)
    client = by_parent({})
    out = recommender.list_all_recommendations()
    assert out["compute_resources_found"] is False
    assert not any(p.endswith(DISK_IDLE) for p in client.calls)  # no Compute probes without Compute resources


def test_configured_locations_skip_inventory_discovery(env):
    assets = MagicMock()
    _api.set_client("asset", assets)
    by_parent({})
    recommender.list_all_recommendations()
    assets.search_all_resources.assert_not_called()


def test_inventory_failure_is_a_warning_not_a_failure(env, monkeypatch):
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "")
    assets = MagicMock()
    assets.search_all_resources.side_effect = PermissionDenied("cloudasset.assets.searchAllResources")
    _api.set_client("asset", assets)
    client = by_parent({(SQL_IDLE, "global"): [rec("from global", units="-2")]})
    out = recommender.list_all_recommendations()
    assert out["ok"] is True and out["warnings"] and "PERMISSION_DENIED" in out["warnings"][0]
    assert [r["description"] for r in out["recommendations"]] == ["from global"]
    assert any("/locations/global/" in p for p in client.calls)


def test_results_are_cached_briefly_and_a_new_client_resets_the_cache(env):
    client = by_parent({(DISK_IDLE, "europe-west1-b"): [rec("x")]})
    recommender.list_all_recommendations()
    first = len(client.calls)
    recommender.list_all_recommendations()
    assert len(client.calls) == first  # served from the cache
    other = by_parent({(DISK_IDLE, "europe-west1-b"): [rec("y")]})  # set_client clears the cache
    out = recommender.list_all_recommendations()
    assert [r["description"] for r in out["recommendations"]] == ["y"] and other.calls


def test_the_number_of_probes_stays_bounded(env, monkeypatch):
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "")
    rows = [MagicMock(asset_type="run.googleapis.com/Service", location=f"region-x{i}") for i in range(1, 60)]
    assets = MagicMock()
    assets.search_all_resources.return_value = rows
    _api.set_client("asset", assets)
    client = by_parent({})
    recommender.list_all_recommendations()
    unknown_kind = [c for c in recommender.CANDIDATES if c.key is None]
    assert len(client.calls) <= len(unknown_kind) * recommender.MAX_PROBE_LOCATIONS


def test_the_page_limit_marks_the_result_as_possibly_truncated(env, monkeypatch):
    monkeypatch.setattr(recommender, "MAX_PER_PROBE", 2)
    by_parent({(DISK_IDLE, "europe-west1-b"): [rec("a", name="1"), rec("b", name="2"), rec("c", name="3")]})
    out = recommender.list_all_recommendations()
    assert out["truncated"] is True and len(out["recommendations"]) == 2


def test_an_invalid_project_is_rejected(env, monkeypatch):
    monkeypatch.setenv("FINOPS_CUSTOMER_PROJECT_ID", "demo-sandbox-0001")
    monkeypatch.setattr(recommender, "PROJECT_ID_RE", __import__("re").compile("^never$"))
    assert recommender.list_all_recommendations()["error_code"] == "INVALID_PARAM"


def test_the_resource_falls_back_to_the_compute_overview_keys(env):
    doc = {
        "description": "d",
        "stateInfo": {"state": "ACTIVE"},
        "content": {"overview": {"resourceName": "//compute/instances/vm1"}},
    }
    assert recommender.parse_recommendation(doc, "idle_vm", "z").resource == "//compute/instances/vm1"
    doc["targetResources"] = ["//generic/target"]
    assert recommender.parse_recommendation(doc, "idle_vm", "z").resource == "//generic/target"


def test_unspecified_priority_is_not_shown(env):
    doc = {"description": "d", "stateInfo": {"state": "ACTIVE"}, "priority": "PRIORITY_UNSPECIFIED"}
    assert recommender.parse_recommendation(doc, "k", "l").priority is None


REAL_DENIAL = (
    "Permission 'recommender.cloudsqlIdleInstanceRecommendations.list' denied on resource "
    "'//recommender.googleapis.com/projects/demo-sandbox-0001/locations/global/recommenders/"
    "google.cloudsql.instance.IdleRecommender' (or it may not exist)."
)


def test_a_denial_keeps_only_the_permission_name_from_googles_long_message(env):
    by_parent({(SQL_IDLE, "global"): PermissionDenied(REAL_DENIAL)})
    status = status_of(recommender.list_all_recommendations(), SQL_IDLE)
    assert status["status"] == "no_permission"
    assert status["detail"] == "Permission recommender.cloudsqlIdleInstanceRecommendations.list denied"


def test_a_denial_without_a_permission_name_falls_back_to_the_first_line(env):
    by_parent({(SQL_IDLE, "global"): PermissionDenied("The caller does not have permission" + chr(10) + "more")})
    assert (
        status_of(recommender.list_all_recommendations(), SQL_IDLE)["detail"] == "The caller does not have permission"
    )


def test_google_recommender_ids_are_not_masked_like_project_ids():
    from finops_agent.audit import mask_text

    text = (
        "denied on '//recommender.googleapis.com/projects/p/locations/global/recommenders/"
        "google.cloudsql.instance.IdleRecommender'"
    )
    assert mask_text(text) == text
    assert mask_text("google.run.service.CostRecommender") == "google.run.service.CostRecommender"
    # a real table reference is still masked
    assert mask_text("demo-sandbox-0001.billing.tbl") == "de***01.billing.tbl"
