"""Test doubles for the Google clients (BigQuery, Recommender, Asset Inventory, Monitoring). Data is synthetic.

Test-only: the product never ships or selects these. Inject them with the set_client() helpers."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

_REC_JSON = {
    "google.compute.instance.IdleResourceRecommender": ("STOP_VM", "Idle VM demo-vm-1", -42.5),
    "google.compute.disk.IdleResourceRecommender": ("SNAPSHOT_AND_DELETE_DISK", "Idle disk demo-disk-1", -8.0),
    "google.compute.address.IdleResourceRecommender": ("DELETE_ADDRESS", "Idle IP demo-ip-1", -7.3),
    "google.compute.instance.MachineTypeRecommender": ("CHANGE_MACHINE_TYPE", "Downsize demo-vm-2", -15.0),
}


class FakeRecommenderClient:
    """Builds real Recommendation protos from JSON so the parsing path is exercised. Synthetic data."""

    def list_recommendations(self, request: dict[str, Any]) -> list[Any]:
        from google.cloud import recommender_v1

        parent = request["parent"]
        rec_id = parent.rsplit("/", 1)[-1]
        if rec_id not in _REC_JSON:  # a recommender this synthetic project does not have
            from google.api_core.exceptions import NotFound

            raise NotFound(f"recommender {rec_id} not found")
        location = parent.split("/locations/")[1].split("/")[0]
        # Like the real API: the address recommender is regional, the others are zonal.
        expected = "us-central1" if rec_id == "google.compute.address.IdleResourceRecommender" else "us-central1-a"
        if location != expected:
            return []
        subtype, desc, cost = _REC_JSON[rec_id]
        units = int(cost)
        doc = {
            "name": f"{parent}/recommendations/fake-1",
            "description": desc,
            "recommenderSubtype": subtype,
            "stateInfo": {"state": "ACTIVE"},
            "primaryImpact": {
                "category": "COST",
                "costProjection": {
                    "cost": {"currencyCode": "USD", "units": str(units), "nanos": round((cost - units) * 1e9)},
                    "duration": "2592000s",
                },
            },
            "content": {"overview": {"resourceName": "//compute.googleapis.com/projects/fake/zones/z/x/demo"}},
        }
        return [recommender_v1.Recommendation.from_json(json.dumps(doc))]


class _FakeAsset:
    def __init__(self, asset_type: str, i: int) -> None:
        self.name = f"//compute.googleapis.com/projects/fake/zones/us-central1-a/x/demo-{i}"
        self.asset_type = asset_type
        self.display_name = f"demo-{i}"
        self.location = "us-central1-a"
        self.state = "RUNNING"
        self.labels = {"env": "dev", "team": "data"}


class FakeAssetClient:
    """With asset_types: two resources of that type. Without: a small mixed inventory."""

    def search_all_resources(self, request: dict[str, Any]) -> list[_FakeAsset]:
        types = request.get("asset_types") or []
        if types:
            return [_FakeAsset(types[0], i) for i in range(2)]
        mixed = ["compute.googleapis.com/Instance"] * 3 + ["storage.googleapis.com/Bucket"] * 2
        mixed += ["container.googleapis.com/Cluster"]
        return [_FakeAsset(t, i) for i, t in enumerate(mixed)]


_SUMMARY = [
    {
        "group_key": "Compute Engine",
        "currency": "USD",
        "gross_cost": 1200.0,
        "credits_total": -100.0,
        "net_cost": 1100.0,
    },
    {"group_key": "BigQuery", "currency": "USD", "gross_cost": 800.0, "credits_total": 0.0, "net_cost": 800.0},
    {"group_key": "Cloud Storage", "currency": "USD", "gross_cost": 300.0, "credits_total": -20.0, "net_cost": 280.0},
]
_TREND = [
    {"group_key": "Compute Engine", "currency": "USD", "current_cost": 300.0, "previous_cost": 240.0},
    {"group_key": "BigQuery", "currency": "USD", "current_cost": 190.0, "previous_cost": 200.0},
    {"group_key": "Cloud Run", "currency": "USD", "current_cost": 40.0, "previous_cost": 0.0},
]


class _FakeJob:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows
        self.total_bytes_billed = 0

    def result(self) -> list[dict[str, Any]]:
        return self._rows


_DRILLDOWN_TOTALS = {"currency": "USD", "total_current": 300.0, "total_previous": 240.0}
_DRILLDOWN = [  # changes +60, +10, -10 add up to the total change of +60
    {"group_key": "N1 Core running in Americas", "current_cost": 240.0, "previous_cost": 180.0, **_DRILLDOWN_TOTALS},
    {"group_key": "Storage PD Capacity", "current_cost": 40.0, "previous_cost": 30.0, **_DRILLDOWN_TOTALS},
    {"group_key": "Network Egress", "current_cost": 20.0, "previous_cost": 30.0, **_DRILLDOWN_TOTALS},
]


DAILY_BASELINE = 20.0  # Compute Engine's cost on each of the 28 days before the latest one
DAILY_LATEST = 20.0  # ...and on the latest complete day; tests raise it to make an anomaly
DAILY_DAYS = 29


def _daily_rows() -> list[dict[str, Any]]:
    """29 complete days ending yesterday for two services, shaped like cost_daily.sql's output."""
    end = datetime.now(UTC).date()
    rows = []
    services = (("Compute Engine", DAILY_BASELINE, DAILY_LATEST), ("BigQuery", 30.0, 30.0))
    for rank, (name, base, latest) in enumerate(services, 1):
        for i in range(DAILY_DAYS):
            day = end - timedelta(days=DAILY_DAYS - i)
            cost = latest if i == DAILY_DAYS - 1 else base
            rows.append({"group_key": name, "currency": "USD", "usage_day": day, "net_cost": cost, "group_rank": rank})
    return rows


class FakeBigQueryClient:
    def query(self, sql: str, job_config: Any = None) -> _FakeJob:
        if "usage_day" in sql:
            return _FakeJob(_daily_rows())
        if "total_current" in sql:
            return _FakeJob([dict(r) for r in _DRILLDOWN])
        return _FakeJob(list(_TREND if "previous_cost" in sql else _SUMMARY))


class FakeMonitoringClient:
    """Builds real TimeSeries protos: three daily points per series; ALIGN_MAX is higher than ALIGN_MEAN."""

    _SERIES = {
        "compute.googleapis.com/instance/cpu/utilization": [
            ("gce_instance", {"instance_id": "1", "zone": "us-central1-a"}, {"instance_name": "demo-vm-1"}, 0.20),
            ("gce_instance", {"instance_id": "2", "zone": "us-central1-a"}, {"instance_name": "demo-vm-2"}, 0.60),
        ],
        "cloudsql.googleapis.com/database/cpu/utilization": [
            ("cloudsql_database", {"database_id": "demo:db-1", "region": "us-central1"}, {}, 0.35),
        ],
        "storage.googleapis.com/storage/total_bytes": [
            ("gcs_bucket", {"bucket_name": "demo-bucket"}, {"storage_class": "STANDARD"}, 1000.0),
            ("gcs_bucket", {"bucket_name": "demo-bucket"}, {"storage_class": "NEARLINE"}, 500.0),
        ],
    }

    def list_time_series(self, request: Any) -> list[Any]:
        from google.cloud import monitoring_v3

        mtype = request.filter.split('"')[1]
        peak = request.aggregation.per_series_aligner == monitoring_v3.Aggregation.Aligner.ALIGN_MAX
        out = []
        for rtype, rlabels, mlabels, base in self._SERIES.get(mtype, []):
            values = [base * f for f in ((1.5, 1.2, 1.0) if peak else (1.0, 0.9, 1.1))]
            out.append(
                monitoring_v3.TimeSeries(
                    metric={"type": mtype, "labels": mlabels},
                    resource={"type": rtype, "labels": rlabels},
                    points=[monitoring_v3.Point(value={"double_value": v}) for v in values],
                )
            )
        return out


@contextmanager
def installed_fakes() -> Iterator[None]:
    """Inject every fake Google client for the duration of the block, then reset."""
    from finops_agent.tools import _api, _runner

    _runner.set_client(FakeBigQueryClient())
    _api.set_client("recommender", FakeRecommenderClient())
    _api.set_client("asset", FakeAssetClient())
    _api.set_client("monitoring", FakeMonitoringClient())
    try:
        yield
    finally:
        _runner.set_client(None)
        for kind in ("recommender", "asset", "monitoring"):
            _api.set_client(kind, None)
