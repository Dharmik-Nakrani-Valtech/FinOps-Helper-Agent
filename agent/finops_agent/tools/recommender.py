"""Recommender API tools. Savings come ONLY from the API cost projection; nothing is estimated here."""

from __future__ import annotations

import concurrent.futures
import dataclasses
import json
import re
import time
from typing import Any

from google.api_core.exceptions import GoogleAPICallError, InvalidArgument, NotFound, PermissionDenied

from ..audit import log_tool_call, mask_text
from ..config import PROJECT_ID_RE, Settings, load_settings
from ..models import (
    AllRecommendationsResult,
    IdleResourcesResult,
    Recommendation,
    RecommendationsResult,
    RecommenderStatus,
    SavingsTotal,
    ToolError,
)
from ._api import call_api, get_asset_client, get_recommender_client, location_cache, recs_cache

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

# VM, disk and machine-type recommenders are per ZONE; the address recommender is per REGION (VERIFY V12).
REGIONAL_TYPES = ("idle_ip",)
ZONE_RE = re.compile(r"^[a-z]+-[a-z]+[0-9]-[a-z]$")
REGION_RE = re.compile(r"^[a-z]+-[a-z]+[0-9]$")
# Asset types whose location tells us where to ask for recommendations.
LOCATION_ASSET_TYPES = (
    "compute.googleapis.com/Instance",
    "compute.googleapis.com/Disk",
    "compute.googleapis.com/Address",
)
LOCATION_CACHE_SECONDS = 300
NO_COMPUTE_NOTE = (
    "No Compute Engine VMs, disks or IP addresses were found in this project, so the Recommender checks wired in "
    "(idle VM, idle disk, idle IP and machine-type rightsizing) have nothing to analyse. "
    "To query specific zones anyway, set FINOPS_RECOMMENDER_LOCATIONS (for example europe-west1-b)."
)


def _err(code: str, message: str) -> dict[str, Any]:
    return ToolError(error_code=code, message=message).model_dump(mode="json")


def _money(cost: dict[str, Any]) -> float:
    return int(cost.get("units", 0) or 0) + (cost.get("nanos", 0) or 0) / 1e9


def parse_recommendation(
    doc: dict[str, Any], recommender_type: str, location: str, label: str | None = None
) -> Recommendation:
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
        # targetResources is generic across recommenders; the overview keys are what the Compute ones also carry.
        resource=(doc.get("targetResources") or [None])[0]
        or ((doc.get("content") or {}).get("overview") or {}).get("resourceName")
        or ((doc.get("content") or {}).get("overview") or {}).get("resource"),
        description=doc.get("description", ""),
        subtype=doc.get("recommenderSubtype", ""),
        state=(doc.get("stateInfo") or {}).get("state", ""),
        impact_category=impact.get("category"),
        projected_cost_change=projected_cost,
        currency=(cost or {}).get("currencyCode"),
        projection_duration_days=None if duration_s is None else duration_s / 86400,
        estimated_monthly_savings=monthly,
        priority=None if doc.get("priority") in (None, "PRIORITY_UNSPECIFIED") else doc["priority"],
        recommender_label=label,
    )


def _locations_for(recommender_type: str, configured: tuple[str, ...]) -> list[str]:
    """Locations that suit this recommender: zones for zonal types, regions (derived from zones if needed) for IPs."""
    if recommender_type in REGIONAL_TYPES:
        regions = {
            loc if REGION_RE.match(loc) else loc.rsplit("-", 1)[0]
            for loc in configured
            if ZONE_RE.match(loc) or REGION_RE.match(loc)
        }
        return sorted(regions)
    return [loc for loc in configured if ZONE_RE.match(loc)]


def _discover_locations(settings: Settings, project: str) -> tuple[str, ...] | ToolError:
    """Zones/regions of the project's VMs, disks and addresses from Cloud Asset Inventory (cached briefly)."""
    key = f"{project}|{settings.customer_sa_email}"
    hit = location_cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < LOCATION_CACHE_SECONDS:
        return hit[1]
    client = get_asset_client(settings)

    def run() -> list[str]:
        found: set[str] = set()
        pager = client.search_all_resources(
            request={
                "scope": f"projects/{project}",
                "query": "",
                "asset_types": list(LOCATION_ASSET_TYPES),
                "page_size": 500,
            }
        )
        for res in pager:
            if ZONE_RE.match(res.location) or REGION_RE.match(res.location):
                found.add(res.location)
        return sorted(found)

    result = call_api(tool="discover_recommender_locations", audit_params={"project": project}, fn=run)
    if isinstance(result, ToolError):
        return result
    locations = tuple(result)
    location_cache[key] = (time.monotonic(), locations)
    return locations


def _fetch(settings: Settings, recommender_type: str, project: str) -> list[Recommendation] | ToolError:
    """List the active recommendations of one recommender type for a project."""
    client = get_recommender_client(settings)
    rec_id = RECOMMENDER_IDS[recommender_type]
    out: list[Recommendation] = []

    def run() -> list[Recommendation]:
        from google.cloud import recommender_v1

        for loc in _locations_for(recommender_type, settings.recommender_locations):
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


def _validate(recommender_type: str, project: str, settings: Settings) -> tuple[str, Settings, ToolError | None]:
    """Check the recommender type and project ID; returns the project, settings and an error if invalid."""
    project = project or settings.customer_project_id
    if recommender_type not in RECOMMENDER_IDS:
        return (
            project,
            settings,
            ToolError(error_code="INVALID_PARAM", message=f"recommender_type must be one of {sorted(RECOMMENDER_IDS)}"),
        )
    if not PROJECT_ID_RE.match(project):
        return project, settings, ToolError(error_code="INVALID_PARAM", message="project is not a valid project ID")
    if not settings.recommender_locations:
        # Nothing configured: take the locations from where the project's VMs, disks and addresses actually are.
        found = _discover_locations(settings, project)
        if isinstance(found, ToolError):
            return project, settings, found
        if found:
            settings = dataclasses.replace(settings, recommender_locations=found)
        # Nothing found is a normal empty answer (the project has no VMs, disks or IPs), not a misconfiguration.
    return project, settings, None


def list_recommendations(recommender_type: str, project: str = "") -> dict[str, Any]:
    """List Recommender API recommendations for a project (max 50).

    Args:
        recommender_type: One of "idle_vm", "idle_disk", "idle_ip", "rightsizing".
        project: Project ID; empty means the onboarded customer project.

    Returns recommendations with the API's own cost projection; estimated_monthly_savings is set only
    when the API projection covers 30 days, and is null otherwise.
    """
    settings = load_settings()
    project, settings, error = _validate(recommender_type, project, settings)
    if error:
        return error.model_dump(mode="json")
    if not settings.recommender_locations:
        return RecommendationsResult(
            data_source=f"Recommender API {RECOMMENDER_IDS[recommender_type]} ({mask_text(project)})",
            recommender_type=recommender_type,
            locations=[],
            recommendations=[],
            truncated=False,
            note=NO_COMPUTE_NOTE,
        ).model_dump(mode="json")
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
    project, settings, error = _validate("idle_vm", project, settings)
    if error:
        return error.model_dump(mode="json")
    if not settings.recommender_locations:
        return IdleResourcesResult(
            data_source=f"Recommender API idle-resource recommenders ({mask_text(project)})",
            locations=[],
            recommendations=[],
            total_estimated_monthly_savings=[],
            unquantified_count=0,
            partial_errors=[],
            note=NO_COMPUTE_NOTE,
        ).model_dump(mode="json")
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


# ---------------------------------------------------------------- every recommender, tolerant of what does not apply

MAX_PER_PROBE = 100
MAX_SHOWN = 500
MAX_PROBE_LOCATIONS = 16
PROBE_WORKERS = 8
RECS_CACHE_SECONDS = 120
LOCATION_SHAPE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


@dataclasses.dataclass(frozen=True)
class Candidate:
    """One recommender to ask about, with its Google ID and display name."""

    recommender_id: str
    label: str
    key: str | None = None  # set for the four Compute recommenders, whose location kind is known


# IDs from docs.cloud.google.com/recommender/docs/recommenders. The location kind of the non-Compute ones is NOT
# confirmed (VERIFY V38), so they are tried at global, multi-regions and regions; locations that do not apply are
# skipped quietly. scripts/check_recommenders.ps1 shows what each does in a real project.
CANDIDATES: tuple[Candidate, ...] = (
    Candidate("google.compute.instance.IdleResourceRecommender", "Idle VM", "idle_vm"),
    Candidate("google.compute.disk.IdleResourceRecommender", "Idle disk", "idle_disk"),
    Candidate("google.compute.address.IdleResourceRecommender", "Idle IP address", "idle_ip"),
    Candidate("google.compute.instance.MachineTypeRecommender", "VM rightsizing", "rightsizing"),
    Candidate("google.cloudsql.instance.IdleRecommender", "Unused Cloud SQL instance"),
    Candidate("google.cloudsql.instance.OverprovisionedRecommender", "Overprovisioned Cloud SQL instance"),
    Candidate("google.run.service.CostRecommender", "Cloud Run: CPU always allocated"),
    Candidate("google.container.DiagnosisRecommender", "Unused GKE cluster"),
    Candidate("google.bigquery.table.PartitionClusterRecommender", "BigQuery: partition or cluster table"),
    Candidate("google.bigquery.capacityCommitments.Recommender", "BigQuery slot commitment"),
    Candidate("google.storage.bucket.SoftDeleteRecommender", "Cloud Storage soft delete"),
    Candidate("google.compute.image.IdleResourceRecommender", "Unused custom image"),
    Candidate("google.compute.commitment.UsageCommitmentRecommender", "Compute committed use discount"),
)


def _region_of(location: str) -> str:
    return location.rsplit("-", 1)[0] if ZONE_RE.match(location) else location


def _inventory_locations(settings: Settings, project: str) -> tuple[tuple[str, ...], tuple[str, ...]] | ToolError:
    """(all locations, Compute locations) of the project's resources from one Cloud Asset search (cached briefly)."""
    base = f"inventory|{project}|{settings.customer_sa_email}"
    hit_all, hit_compute = location_cache.get(base + "|all"), location_cache.get(base + "|compute")
    now = time.monotonic()
    if hit_all and hit_compute and now - hit_all[0] < LOCATION_CACHE_SECONDS:
        return hit_all[1], hit_compute[1]
    client = get_asset_client(settings)

    def run() -> list[tuple[str, str]]:
        pager = client.search_all_resources(request={"scope": f"projects/{project}", "query": "", "page_size": 500})
        out: list[tuple[str, str]] = []
        for res in pager:
            loc = str(res.location).lower()
            if LOCATION_SHAPE_RE.match(loc):
                out.append((res.asset_type, loc))
            if len(out) >= 500:
                break
        return out

    found = call_api(tool="discover_inventory_locations", audit_params={"project": project}, fn=run)
    if isinstance(found, ToolError):
        return found
    all_locs = tuple(sorted({loc for _, loc in found}))
    compute = tuple(sorted({loc for asset_type, loc in found if asset_type in LOCATION_ASSET_TYPES}))
    location_cache[base + "|all"] = (now, all_locs)
    location_cache[base + "|compute"] = (now, compute)
    return all_locs, compute


def _candidate_locations(cand: Candidate, pool: tuple[str, ...], compute_pool: tuple[str, ...]) -> list[str]:
    if cand.key:
        return _locations_for(cand.key, compute_pool)
    # Kind unknown: global, multi-regions and regions only (zones are turned into their region to save calls).
    regions = sorted({_region_of(loc) for loc in pool} - {"global"})
    return (["global"] + regions)[:MAX_PROBE_LOCATIONS]


@dataclasses.dataclass
class _Probe:
    """The outcome of asking one recommender at one location."""

    cand: Candidate
    location: str
    status: str  # ok | no_permission | not_applicable | error
    docs: list[dict[str, Any]]
    detail: str | None = None


PERMISSION_NAME_RE = re.compile(r"Permission '?([A-Za-z][A-Za-z0-9_.]*)'? denied")


def _denied_detail(exc: Exception) -> str:
    """'Permission recommender.xxx.list denied' when Google names it, else its first line."""
    match = PERMISSION_NAME_RE.search(str(getattr(exc, "message", "") or exc))
    return f"Permission {match.group(1)} denied" if match else _first_line(exc)


def _first_line(exc: Exception) -> str:
    lines = str(getattr(exc, "message", "") or exc).strip().splitlines()
    return mask_text(lines[0])[:200] if lines else type(exc).__name__


def _probe(client: Any, project: str, cand: Candidate, location: str) -> _Probe:
    from google.cloud import recommender_v1

    parent = f"projects/{project}/locations/{location}/recommenders/{cand.recommender_id}"
    try:
        docs: list[dict[str, Any]] = []
        for rec in client.list_recommendations(request={"parent": parent, "page_size": MAX_PER_PROBE}):
            docs.append(json.loads(recommender_v1.Recommendation.to_json(rec, use_integers_for_enums=False)))
            if len(docs) >= MAX_PER_PROBE:
                break
        return _Probe(cand, location, "ok", docs)
    except PermissionDenied as exc:
        return _Probe(cand, location, "no_permission", [], _denied_detail(exc))
    except (InvalidArgument, NotFound):
        return _Probe(cand, location, "not_applicable", [])
    except GoogleAPICallError as exc:
        return _Probe(cand, location, "error", [], _first_line(exc))
    except Exception as exc:  # auth failures etc.; never raise out of a worker thread
        return _Probe(cand, location, "error", [], type(exc).__name__)


def _status_for(cand: Candidate, probes: list[_Probe], active: int) -> RecommenderStatus:
    """Combine a recommender's probes into one status line: ok, no permission, not applicable or error."""
    ok = [p for p in probes if p.status == "ok"]
    denied = [p for p in probes if p.status == "no_permission"]
    errors = [p for p in probes if p.status == "error"]
    if ok:
        return RecommenderStatus(
            recommender_id=cand.recommender_id,
            label=cand.label,
            status="ok",
            locations=sorted({p.location for p in ok}),
            count=active,
        )
    if denied:
        return RecommenderStatus(
            recommender_id=cand.recommender_id,
            label=cand.label,
            status="no_permission",
            locations=sorted({p.location for p in denied}),
            count=0,
            detail=denied[0].detail,
        )
    if errors:
        return RecommenderStatus(
            recommender_id=cand.recommender_id,
            label=cand.label,
            status="error",
            locations=sorted({p.location for p in errors}),
            count=0,
            detail=errors[0].detail,
        )
    return RecommenderStatus(
        recommender_id=cand.recommender_id,
        label=cand.label,
        status="not_applicable",
        locations=sorted({p.location for p in probes}),
        count=0,
    )


def list_all_recommendations() -> dict[str, Any]:
    """ALL active recommendations for the onboarded project, from every supported Recommender API recommender.

    Covers Compute (idle VM, disk, IP, rightsizing), Cloud SQL, Cloud Run, GKE, BigQuery, Cloud Storage, images and
    committed use discounts. Recommenders that do not apply to this project, or that the read-only account may not read,
    are reported in `recommenders` (status not_applicable / no_permission) and never fail the call.
    Savings are copied from the API cost projection; estimated_monthly_savings is null without a 30-day projection.
    """
    started = time.perf_counter()
    settings = load_settings()
    project = settings.customer_project_id
    if not PROJECT_ID_RE.match(project):
        return _err("INVALID_PARAM", "project is not a valid project ID")
    cache_key = f"{project}|{settings.customer_sa_email}|{','.join(settings.recommender_locations)}"
    hit = recs_cache.get(cache_key)
    if hit is not None and time.monotonic() - hit[0] < RECS_CACHE_SECONDS:
        return hit[1]

    warnings: list[str] = []
    configured = settings.recommender_locations
    if configured:
        pool, compute_pool = configured, configured
        compute_found = True
    else:
        inv = _inventory_locations(settings, project)
        if isinstance(inv, ToolError):
            warnings.append(
                f"Could not read the resource inventory ({inv.error_code}); "
                "only 'global' was tried for most recommenders."
            )
            pool, compute_pool = (), ()
        else:
            pool, compute_pool = inv
        compute_found = bool(compute_pool)

    client = get_recommender_client(settings)
    jobs = [(c, loc) for c in CANDIDATES for loc in _candidate_locations(c, pool, compute_pool)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=PROBE_WORKERS) as pool_executor:
        probes = list(pool_executor.map(lambda job: _probe(client, project, job[0], job[1]), jobs))

    by_candidate: dict[str, list[_Probe]] = {c.recommender_id: [] for c in CANDIDATES}
    for p in probes:
        by_candidate[p.cand.recommender_id].append(p)

    recs: list[Recommendation] = []
    statuses: list[RecommenderStatus] = []
    hit_page_limit = False
    for cand in CANDIDATES:
        cand_probes = by_candidate[cand.recommender_id]
        active = 0
        for p in cand_probes:
            if p.status != "ok":
                continue
            hit_page_limit = hit_page_limit or len(p.docs) >= MAX_PER_PROBE
            for doc in p.docs:
                rec = parse_recommendation(doc, cand.key or cand.recommender_id, p.location, cand.label)
                if (
                    rec.state == "ACTIVE"
                ):  # dismissed, claimed, succeeded and failed ones are not recommendations to act on
                    recs.append(rec)
                    active += 1
        statuses.append(
            _status_for(cand, cand_probes, active)
            if cand_probes
            else RecommenderStatus(
                recommender_id=cand.recommender_id, label=cand.label, status="not_applicable", locations=[], count=0
            )
        )

    recs.sort(key=lambda r: (r.estimated_monthly_savings is None, -(r.estimated_monthly_savings or 0.0), r.description))
    totals: dict[str, float] = {}
    unquantified = 0
    for r in recs:
        if r.estimated_monthly_savings is None or r.currency is None:
            unquantified += 1
        else:
            totals[r.currency] = totals.get(r.currency, 0.0) + r.estimated_monthly_savings
    truncated = hit_page_limit or len(recs) > MAX_SHOWN
    result = AllRecommendationsResult(
        data_source=f"Recommender API, {len(CANDIDATES)} recommenders ({mask_text(project)})",
        recommendations=recs[:MAX_SHOWN],
        recommenders=statuses,
        locations_probed=sorted({p.location for p in probes}),
        compute_resources_found=compute_found,
        total_estimated_monthly_savings=[SavingsTotal(currency=c, amount=a) for c, a in sorted(totals.items())],
        unquantified_count=unquantified,
        truncated=truncated,
        warnings=warnings,
    ).model_dump(mode="json")
    log_tool_call(
        tool="list_all_recommendations",
        params={"project": project, "probes": len(jobs)},
        status="ok",
        row_count=len(recs),
        latency_ms=(time.perf_counter() - started) * 1000,
    )
    recs_cache[cache_key] = (time.monotonic(), result)
    return result
