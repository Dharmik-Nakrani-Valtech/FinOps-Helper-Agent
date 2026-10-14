"""Offline stand-in for BigQuery so `adk web` runs without cloud access. Data is synthetic."""

from __future__ import annotations

import json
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
        if "/locations/us-central1-a/" not in parent:
            return []
        subtype, desc, cost = _REC_JSON[parent.rsplit("/", 1)[-1]]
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
    def search_all_resources(self, request: dict[str, Any]) -> list[_FakeAsset]:
        return [_FakeAsset(request["asset_types"][0], i) for i in range(2)]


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


class FakeBigQueryClient:
    def query(self, sql: str, job_config: Any = None) -> _FakeJob:
        return _FakeJob(list(_TREND if "previous_cost" in sql else _SUMMARY))
