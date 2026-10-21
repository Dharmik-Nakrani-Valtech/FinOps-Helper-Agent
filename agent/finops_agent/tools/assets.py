"""Asset Inventory tool: resource and label lookup (read-only)."""

from __future__ import annotations

import re
from typing import Any

from ..audit import mask_text
from ..config import PROJECT_ID_RE, load_settings
from ..models import AssetResource, AssetSearchResult, InventoryResult, ToolError, TypeCount
from ._api import call_api, get_asset_client

MAX_RESULTS = 50
MAX_INVENTORY = 500  # also the Asset API's maximum page size
LABEL_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")
LABEL_VALUE_RE = re.compile(r"^[a-z0-9_-]{1,63}$")

ASSET_TYPES = {
    "compute_instance": "compute.googleapis.com/Instance",
    "compute_disk": "compute.googleapis.com/Disk",
    "compute_address": "compute.googleapis.com/Address",
    "storage_bucket": "storage.googleapis.com/Bucket",
    "bigquery_dataset": "bigquery.googleapis.com/Dataset",
    "cloudsql_instance": "sqladmin.googleapis.com/Instance",
    "gke_cluster": "container.googleapis.com/Cluster",
    "cloud_run_service": "run.googleapis.com/Service",
    "cloud_function": "cloudfunctions.googleapis.com/Function",  # 2nd gen
    "cloud_function_v1": "cloudfunctions.googleapis.com/CloudFunction",  # 1st gen
}


def _err(code: str, message: str) -> dict[str, Any]:
    return ToolError(error_code=code, message=message).model_dump(mode="json")


def find_resources(
    asset_type: str, project: str = "", label_key: str = "", label_value: str = "", limit: int = 20
) -> dict[str, Any]:
    """Find resources in a project via Cloud Asset Inventory, optionally filtered by a label.

    Args:
        asset_type: One of "compute_instance", "compute_disk", "compute_address", "storage_bucket",
            "bigquery_dataset", "cloudsql_instance", "gke_cluster", "cloud_run_service",
            "cloud_function" (2nd gen), "cloud_function_v1" (1st gen).
        project: Project ID; empty means the onboarded customer project.
        label_key: Optional label key (lowercase letters, digits, _ or -).
        label_value: Optional label value; requires label_key.
        limit: 1 to 50 results.
    """
    settings = load_settings()
    project = project or settings.customer_project_id
    if asset_type not in ASSET_TYPES:
        return _err("INVALID_PARAM", f"asset_type must be one of {sorted(ASSET_TYPES)}")
    if not PROJECT_ID_RE.match(project):
        return _err("INVALID_PARAM", "project is not a valid project ID")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_RESULTS:
        return _err("INVALID_PARAM", f"limit must be an integer between 1 and {MAX_RESULTS}")
    if label_value and not label_key:
        return _err("INVALID_PARAM", "label_value requires label_key")
    if label_key and not LABEL_KEY_RE.match(label_key):
        return _err("INVALID_PARAM", "label_key must match ^[a-z][a-z0-9_-]{0,62}$")
    if label_value and not LABEL_VALUE_RE.match(label_value):
        return _err("INVALID_PARAM", "label_value must match ^[a-z0-9_-]{1,63}$")

    # Both label parts are regex-validated above, so the query string cannot carry extra clauses.
    query = ""
    if label_key:
        query = f"labels.{label_key}={label_value}" if label_value else f"labels.{label_key}:*"
    client = get_asset_client(settings)

    def run() -> list[AssetResource]:
        pager = client.search_all_resources(
            request={
                "scope": f"projects/{project}",
                "query": query,
                "asset_types": [ASSET_TYPES[asset_type]],
                "page_size": limit,
            }
        )
        out: list[AssetResource] = []
        for res in pager:
            out.append(
                AssetResource(
                    name=res.name,
                    asset_type=res.asset_type,
                    display_name=res.display_name,
                    location=res.location,
                    state=res.state,
                    labels=dict(res.labels),
                )
            )
            if len(out) >= limit:
                break
        return out

    found = call_api(
        tool="find_resources",
        audit_params={"asset_type": asset_type, "project": project, "label_key": label_key, "limit": limit},
        fn=run,
    )
    if isinstance(found, ToolError):
        return found.model_dump(mode="json")
    return AssetSearchResult(
        data_source=f"Cloud Asset Inventory searchAllResources ({mask_text(project)}); eventually consistent",
        asset_type=ASSET_TYPES[asset_type],
        resources=found,
        truncated=len(found) >= limit,
    ).model_dump(mode="json")


def get_inventory(limit: int = MAX_INVENTORY) -> dict[str, Any]:
    """Inventory of ALL resources in the onboarded project, any type, via Cloud Asset Inventory.

    Args:
        limit: 1 to 500 resources.

    Returns counts per asset type plus the resources (name, type, location, state, labels). When truncated is
    true there are more resources than returned and the counts cover only the returned ones.
    """
    settings = load_settings()
    project = settings.customer_project_id
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_INVENTORY:
        return _err("INVALID_PARAM", f"limit must be an integer between 1 and {MAX_INVENTORY}")
    if not PROJECT_ID_RE.match(project):
        return _err("INVALID_PARAM", "project is not a valid project ID")
    client = get_asset_client(settings)

    def run() -> list[AssetResource]:
        pager = client.search_all_resources(
            request={"scope": f"projects/{project}", "query": "", "page_size": MAX_INVENTORY}
        )
        out: list[AssetResource] = []
        for res in pager:
            out.append(
                AssetResource(
                    name=res.name,
                    asset_type=res.asset_type,
                    display_name=res.display_name,
                    location=res.location,
                    state=res.state,
                    labels=dict(res.labels),
                )
            )
            if len(out) > limit:  # one extra row tells us there is more
                break
        return out

    found = call_api(tool="get_inventory", audit_params={"project": project, "limit": limit}, fn=run)
    if isinstance(found, ToolError):
        return found.model_dump(mode="json")
    truncated = len(found) > limit
    resources = found[:limit]
    counts: dict[str, int] = {}
    for r in resources:
        counts[r.asset_type] = counts.get(r.asset_type, 0) + 1
    return InventoryResult(
        data_source=f"Cloud Asset Inventory searchAllResources ({mask_text(project)})",
        total=len(resources),
        by_type=[TypeCount(asset_type=t, count=c) for t, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))],
        resources=resources,
        truncated=truncated,
    ).model_dump(mode="json")
