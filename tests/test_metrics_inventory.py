from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import PermissionDenied
from google.cloud import monitoring_v3

from fakes import FakeAssetClient, FakeMonitoringClient
from finops_agent.tools import _api, assets, metrics


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("FINOPS_CUSTOMER_PROJECT_ID", "demo-sandbox-0001")
    monkeypatch.setenv("FINOPS_CUSTOMER_SA_EMAIL", "finops-ro@demo-sandbox-0001.iam.gserviceaccount.com")
    monkeypatch.setenv("FINOPS_BILLING_TABLE", "demo-sandbox-0001.billing.tbl")
    yield
    _api.set_client("monitoring", None)
    _api.set_client("asset", None)


def test_metrics_request_shape(env):
    client = MagicMock()
    client.list_time_series.return_value = []
    _api.set_client("monitoring", client)
    out = metrics.get_resource_metrics("vm_cpu", days=3)
    assert out["ok"] is True and out["resources"] == []
    mean_req, max_req = (c.kwargs["request"] for c in client.list_time_series.call_args_list)
    assert mean_req.name == "projects/demo-sandbox-0001"
    assert mean_req.filter == 'metric.type = "compute.googleapis.com/instance/cpu/utilization"'
    assert mean_req.aggregation.alignment_period.days == 1  # a dict would silently become 0
    assert mean_req.aggregation.per_series_aligner == monitoring_v3.Aggregation.Aligner.ALIGN_MEAN
    assert max_req.aggregation.per_series_aligner == monitoring_v3.Aggregation.Aligner.ALIGN_MAX
    assert (mean_req.interval.end_time - mean_req.interval.start_time).days == 3
    assert out["time_range"]["start"] < out["time_range"]["end"]


def test_metrics_average_and_peak(env):
    _api.set_client("monitoring", FakeMonitoringClient())
    out = metrics.get_resource_metrics("vm_cpu")
    vm1 = next(r for r in out["resources"] if r["name"] == "demo-vm-1")
    assert vm1["average"] == pytest.approx(0.20)  # mean of daily means 0.20, 0.18, 0.22
    assert vm1["peak"] == pytest.approx(0.30)  # highest daily maximum
    assert vm1["labels"]["instance_name"] == "demo-vm-1" and vm1["labels"]["zone"] == "us-central1-a"


def test_metrics_limit_and_truncation(env):
    _api.set_client("monitoring", FakeMonitoringClient())
    out = metrics.get_resource_metrics("vm_cpu", limit=1)
    assert len(out["resources"]) == 1 and out["truncated"] is True


def test_metrics_order_decides_which_resources_survive_the_limit(env):
    _api.set_client("monitoring", FakeMonitoringClient())
    busiest = metrics.get_resource_metrics("vm_cpu", limit=1)
    idlest = metrics.get_resource_metrics("vm_cpu", limit=1, order="lowest_first")
    assert [r["name"] for r in busiest["resources"]] == ["demo-vm-2"]  # average 0.60
    assert [r["name"] for r in idlest["resources"]] == ["demo-vm-1"]  # average 0.20
    assert idlest["truncated"] is True
    both = metrics.get_resource_metrics("vm_cpu", order="lowest_first")
    assert [r["name"] for r in both["resources"]] == ["demo-vm-1", "demo-vm-2"]


def test_metrics_rejects_an_unknown_order(env):
    out = metrics.get_resource_metrics("vm_cpu", order="random")
    assert out["ok"] is False and out["error_code"] == "INVALID_PARAM"


def test_metrics_series_without_known_label_is_still_named(env):
    client = MagicMock()
    client.list_time_series.return_value = [
        monitoring_v3.TimeSeries(
            metric={"type": "x"},
            resource={"type": "other", "labels": {"foo": "bar"}},
            points=[monitoring_v3.Point(value={"double_value": 0.5})],
        )
    ]
    _api.set_client("monitoring", client)
    (row,) = metrics.get_resource_metrics("cloudsql_cpu")["resources"]
    assert row["name"] == "foo=bar"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"metric": "gpu"},
        {"metric": "vm_cpu", "days": 0},
        {"metric": "vm_cpu", "days": 15},
        {"metric": "vm_cpu", "limit": 51},
    ],
)
def test_metrics_validates_params(env, kwargs):
    assert metrics.get_resource_metrics(**kwargs)["error_code"] == "INVALID_PARAM"


def test_metrics_permission_denied_is_a_value(env):
    client = MagicMock()
    client.list_time_series.side_effect = PermissionDenied("monitoring.timeSeries.list")
    _api.set_client("monitoring", client)
    out = metrics.get_resource_metrics("vm_cpu")
    assert out["ok"] is False and out["error_code"] == "PERMISSION_DENIED"


def test_inventory_counts_and_truncation(env):
    _api.set_client("asset", FakeAssetClient())
    out = assets.get_inventory()
    assert out["total"] == 6 and out["truncated"] is False
    assert out["by_type"][0] == {"asset_type": "compute.googleapis.com/Instance", "count": 3}
    small = assets.get_inventory(limit=4)
    assert small["total"] == 4 and small["truncated"] is True


def test_inventory_searches_every_type_in_the_project(env):
    client = MagicMock()
    client.search_all_resources.return_value = []
    _api.set_client("asset", client)
    assets.get_inventory()
    req = client.search_all_resources.call_args.kwargs["request"]
    assert req["scope"] == "projects/demo-sandbox-0001" and "asset_types" not in req


@pytest.mark.parametrize("limit", [0, 501, True])
def test_inventory_validates_limit(env, limit):
    assert assets.get_inventory(limit)["error_code"] == "INVALID_PARAM"
