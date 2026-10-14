"""Recommender API tools. Savings come ONLY from the API cost projection; nothing is estimated here."""

from __future__ import annotations

import json
from typing import Any

from ..audit import mask_text
from ..config import PROJECT_ID_RE, Settings, load_settings
from ..models import IdleResourcesResult, Recommendation, RecommendationsResult, SavingsTotal, ToolError
from ._api import call_api, get_recommender_client

MAX_RECOMMENDATIONS = 50
MONTH_SECONDS = 30 * 24 * 3600  # the API reports savings over a duration; we only expose monthly if it is exactly this

# key -> Recommender ID (confirmed in docs; see docs/ASSUMPTIONS.md)
RECOMMENDER_IDS = {
    "idle_vm": "google.compute.instance.IdleResourceRecommender",
    "idle_disk": "google.compute.disk.IdleResourceRecommender",
    "idle_ip": "google.compute.address.IdleResourceRecommender",
    "rightsizing": "google.compute.instance.MachineTypeRecommender",
}
IDLE_TYPES = ("idle_vm", "idle_disk", "idle_ip")


def _err(code: str, message: str) -> dict[str, Any]:
    return ToolError(error_code=code, message=message).model_dump(mode="json")


def _money(cost: dict[str, Any]) -> float:
    return int(cost.get("units", 0) or 0) + (cost.get("nanos", 0) or 0) / 1e9


def parse_recommendation(doc: dict[str, Any], recommender_type: str, location: str) -> Recommendation:
    """Map an API recommendation (JSON form) to our model. Cost fields are copied, never computed."""
    impact = doc.get("primaryImpact") or {}
    projection = impact.get("costProjection") or {}
    cost = projection.get("cost")
    duration_s = int(str(projection.get("duration", "0s")).rstrip("s") or 0) or None
    projected_cost = _money(cost) if cost else None
    monthly = None
    if projected_cost is not None and duration_s == MONTH_SECONDS:
        monthly = -projected_cost  # API reports savings as a negative cost change (VERIFY: docs/ASSUMPTIONS.md)
    return Recommendation(
        recommender_type=recommender_type,
        location=location,
        resource=((doc.get("content") or {}).get("overview") or {}).get("resourceName")
        or ((doc.get("content") or {}).get("overview") or {}).get("resource"),
        description=doc.get("description", ""),
        subtype=doc.get("recommenderSubtype", ""),
        state=(doc.get("stateInfo") or {}).get("state", ""),
        impact_category=impact.get("category"),
        projected_cost_change=projected_cost,
        currency=(cost or {}).get("currencyCode"),
        projection_duration_days=None if duration_s is None else duration_s / 86400,
        estimated_monthly_savings=monthly,
    )


def _fetch(settings: Settings, recommender_type: str, project: str) -> list[Recommendation] | ToolError:
    client = get_recommender_client(settings)
    rec_id = RECOMMENDER_IDS[recommender_type]
    out: list[Recommendation] = []

    def run() -> list[Recommendation]:
        from google.cloud import recommender_v1

        for loc in settings.recommender_locations:
            parent = f"projects/{project}/locations/{loc}/recommenders/{rec_id}"
            for rec in client.list_recommendations(request={"parent": parent, "page_size": MAX_RECOMMENDATIONS}):
                doc = json.loads(recommender_v1.Recommendation.to_json(rec, use_integers_for_enums=False))
                out.append(parse_recommendation(doc, recommender_type, loc))
                if len(out) >= MAX_RECOMMENDATIONS:
                    return out
        return out

    return call_api(
        tool="list_recommendations",
        audit_params={"recommender_type": recommender_type, "project": project},
        fn=run,
    )


def _validate(recommender_type: str, project: str, settings: Settings) -> tuple[str, ToolError | None]:
    project = project or settings.customer_project_id
    if recommender_type not in RECOMMENDER_IDS:
        return project, ToolError(
            error_code="INVALID_PARAM", message=f"recommender_type must be one of {sorted(RECOMMENDER_IDS)}"
        )
    if not PROJECT_ID_RE.match(project):
        return project, ToolError(error_code="INVALID_PARAM", message="project is not a valid project ID")
    if not settings.recommender_locations:
        return project, ToolError(
            error_code="NOT_CONFIGURED",
            message="Set FINOPS_RECOMMENDER_LOCATIONS (comma-separated zones/regions) to query recommendations.",
        )
    return project, None


def list_recommendations(recommender_type: str, project: str = "") -> dict[str, Any]:
    """List Recommender API recommendations for a project (max 50).

    Args:
        recommender_type: One of "idle_vm", "idle_disk", "idle_ip", "rightsizing".
        project: Project ID; empty means the onboarded customer project.

    Returns recommendations with the API's own cost projection; estimated_monthly_savings is set only
    when the API projection covers 30 days, and is null otherwise.
    """
    settings = load_settings()
    project, error = _validate(recommender_type, project, settings)
    if error:
        return error.model_dump(mode="json")
    fetched = _fetch(settings, recommender_type, project)
    if isinstance(fetched, ToolError):
        return fetched.model_dump(mode="json")
    return RecommendationsResult(
        data_source=f"Recommender API {RECOMMENDER_IDS[recommender_type]} ({mask_text(project)})",
        recommender_type=recommender_type,
        locations=list(settings.recommender_locations),
        recommendations=fetched,
        truncated=len(fetched) >= MAX_RECOMMENDATIONS,
    ).model_dump(mode="json")


def list_idle_resources(project: str = "") -> dict[str, Any]:
    """Idle VMs, disks and IPs with estimated monthly savings taken only from the Recommender API.

    Args:
        project: Project ID; empty means the onboarded customer project.
    """
    settings = load_settings()
    project, error = _validate("idle_vm", project, settings)
    if error:
        return error.model_dump(mode="json")
    recs: list[Recommendation] = []
    errors: list[dict[str, str]] = []
    for rtype in IDLE_TYPES:
        fetched = _fetch(settings, rtype, project)
        if isinstance(fetched, ToolError):
            errors.append({"recommender_type": rtype, "error_code": fetched.error_code})
        else:
            recs.extend(fetched)
    if errors and len(errors) == len(IDLE_TYPES):
        return _err("API_ERROR", "All idle-resource recommender calls failed; check onboarding and API enablement.")
    totals: dict[str, float] = {}
    unquantified = 0
    for r in recs:
        if r.estimated_monthly_savings is None or r.currency is None:
            unquantified += 1
        else:
            totals[r.currency] = totals.get(r.currency, 0.0) + r.estimated_monthly_savings
    return IdleResourcesResult(
        data_source=f"Recommender API idle-resource recommenders ({mask_text(project)})",
        locations=list(settings.recommender_locations),
        recommendations=recs,
        total_estimated_monthly_savings=[SavingsTotal(currency=c, amount=a) for c, a in sorted(totals.items())],
        unquantified_count=unquantified,
        partial_errors=errors,
    ).model_dump(mode="json")
