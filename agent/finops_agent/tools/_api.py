"""Shared client factories and an audited call wrapper for Recommender and Asset Inventory."""

from __future__ import annotations

import time
from collections.abc import Callable
from functools import lru_cache
from typing import Any

from google.api_core.exceptions import GoogleAPICallError, PermissionDenied

from ..audit import log_tool_call
from ..auth import CLOUD_PLATFORM_SCOPE, get_impersonated_credentials
from ..config import Settings
from ..models import ToolError

_overrides: dict[str, Any] = {}

# Recommender locations discovered from the asset inventory: key -> (monotonic time, locations).
location_cache: dict[str, tuple[float, tuple[str, ...]]] = {}
# Finished 'all recommendations' results: key -> (monotonic time, result dict).
recs_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def set_client(kind: str, client: Any) -> None:
    """Inject a client for 'recommender', 'asset' or 'monitoring' (tests). Pass None to reset."""
    if client is None:
        _overrides.pop(kind, None)
    else:
        _overrides[kind] = client
    location_cache.clear()
    recs_cache.clear()
    _real_recommender.cache_clear()
    _real_asset.cache_clear()
    _real_monitoring.cache_clear()


@lru_cache(maxsize=4)
def _real_recommender(project: str, sa_email: str) -> Any:
    from google.cloud import recommender_v1

    creds = get_impersonated_credentials(sa_email, scopes=(CLOUD_PLATFORM_SCOPE,))
    return recommender_v1.RecommenderClient(credentials=creds, client_options={"quota_project_id": project})


@lru_cache(maxsize=4)
def _real_asset(project: str, sa_email: str) -> Any:
    from google.cloud import asset_v1

    creds = get_impersonated_credentials(sa_email, scopes=(CLOUD_PLATFORM_SCOPE,))
    return asset_v1.AssetServiceClient(credentials=creds, client_options={"quota_project_id": project})


@lru_cache(maxsize=4)
def _real_monitoring(project: str, sa_email: str) -> Any:
    from google.cloud import monitoring_v3

    creds = get_impersonated_credentials(sa_email, scopes=(CLOUD_PLATFORM_SCOPE,))
    return monitoring_v3.MetricServiceClient(credentials=creds, client_options={"quota_project_id": project})


def get_recommender_client(settings: Settings) -> Any:
    """Recommender client for this project's read-only account (a test client when one is set)."""
    if "recommender" in _overrides:
        return _overrides["recommender"]
    return _real_recommender(settings.customer_project_id, settings.customer_sa_email)


def get_asset_client(settings: Settings) -> Any:
    """Cloud Asset Inventory client for this project's read-only account (a test client when one is set)."""
    if "asset" in _overrides:
        return _overrides["asset"]
    return _real_asset(settings.customer_project_id, settings.customer_sa_email)


def get_monitoring_client(settings: Settings) -> Any:
    """Cloud Monitoring client for this project's read-only account (a test client when one is set)."""
    if "monitoring" in _overrides:
        return _overrides["monitoring"]
    return _real_monitoring(settings.customer_project_id, settings.customer_sa_email)


def call_api[T](*, tool: str, audit_params: dict[str, Any], fn: Callable[[], list[T]]) -> list[T] | ToolError:
    """Run fn (which must return a list), audit-log it, and turn failures into ToolError values."""
    start = time.perf_counter()
    try:
        result = fn()
    except PermissionDenied as exc:
        log_tool_call(
            tool=tool,
            params=audit_params,
            status="error",
            latency_ms=(time.perf_counter() - start) * 1000,
            error=str(exc),
        )
        return ToolError(
            error_code="PERMISSION_DENIED",
            message="The read-only service account lacks a required role or the API is disabled. Check onboarding.",
        )
    except GoogleAPICallError as exc:
        log_tool_call(
            tool=tool,
            params=audit_params,
            status="error",
            latency_ms=(time.perf_counter() - start) * 1000,
            error=str(exc),
        )
        return ToolError(error_code="API_ERROR", message="The Google API call failed.")
    except Exception as exc:  # auth/impersonation failures etc.; never leak details to the model
        log_tool_call(
            tool=tool,
            params=audit_params,
            status="error",
            latency_ms=(time.perf_counter() - start) * 1000,
            error=type(exc).__name__,
        )
        return ToolError(error_code="BACKEND_UNAVAILABLE", message="Could not reach the Google API.")
    log_tool_call(
        tool=tool,
        params=audit_params,
        status="ok",
        row_count=len(result),
        latency_ms=(time.perf_counter() - start) * 1000,
    )
    return result
