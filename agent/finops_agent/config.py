"""Runtime settings: environment defaults plus a per-request override (multi-customer web use)."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

PROJECT_ID_RE = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
SA_EMAIL_RE = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z][a-z0-9-]{4,28}[a-z0-9]\.iam\.gserviceaccount\.com$")
# <project>.<dataset>.<table>; the only identifier ever substituted into SQL, so it is strictly validated.
TABLE_RE = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]\.[A-Za-z0-9_]{1,100}\.[A-Za-z0-9_]{1,100}$")
LOCATION_RE = re.compile(r"^(global|[a-z]+-[a-z]+[0-9](-[a-z])?)$")

DEFAULT_MAX_BYTES_BILLED = 5 * 1024**3  # 5 GiB hard cap per query
DEFAULT_MODEL = "gemini-2.5-flash"  # unverified default (VERIFY V15)


@dataclass(frozen=True)
class Settings:
    backend: str  # "bigquery" or "fake"
    customer_project_id: str
    customer_sa_email: str
    billing_table: str
    max_bytes_billed: int
    model: str
    recommender_locations: tuple[str, ...]
    partition_mode: str  # "ingestion" (_PARTITIONTIME) or "usage_start_time" (field-partitioned export)


_override: ContextVar[Settings | None] = ContextVar("finops_settings_override", default=None)


@contextmanager
def use_settings(settings: Settings) -> Iterator[None]:
    """Make load_settings() return `settings` inside the block (per request/task)."""
    token = _override.set(settings)
    try:
        yield
    finally:
        _override.reset(token)


def make_settings(
    project_id: str,
    sa_email: str,
    billing_table: str,
    locations: tuple[str, ...] | None = None,
) -> Settings:
    """Validate and build Settings for one customer; backend/limits/model come from the environment."""
    backend = os.environ.get("FINOPS_BACKEND", "fake")
    if backend not in {"bigquery", "fake"}:
        raise ValueError("FINOPS_BACKEND must be 'bigquery' or 'fake'")
    if not PROJECT_ID_RE.match(project_id):
        raise ValueError("project ID is not valid")
    if not TABLE_RE.match(billing_table):
        raise ValueError("billing table must look like <project>.<dataset>.<table>")
    if backend == "bigquery" and not SA_EMAIL_RE.match(sa_email):
        raise ValueError("service account email is not valid")
    if locations is None:
        default_locs = "us-central1-a,us-central1" if backend == "fake" else ""
        raw = os.environ.get("FINOPS_RECOMMENDER_LOCATIONS", default_locs)
        locations = tuple(x.strip() for x in raw.split(",") if x.strip())
    if not all(LOCATION_RE.match(x) for x in locations):
        raise ValueError("FINOPS_RECOMMENDER_LOCATIONS must be comma-separated GCP regions/zones")
    partition_mode = os.environ.get("FINOPS_PARTITION_MODE", "ingestion")
    if partition_mode not in {"ingestion", "usage_start_time"}:
        raise ValueError("FINOPS_PARTITION_MODE must be 'ingestion' or 'usage_start_time'")
    return Settings(
        backend=backend,
        customer_project_id=project_id,
        customer_sa_email=sa_email,
        billing_table=billing_table,
        max_bytes_billed=int(os.environ.get("FINOPS_MAX_BYTES_BILLED", DEFAULT_MAX_BYTES_BILLED)),
        model=model_name(),
        recommender_locations=locations,
        partition_mode=partition_mode,
    )


def model_name() -> str:
    """Model id; independent of any customer config so the agent can be imported without it."""
    return os.environ.get("FINOPS_MODEL", DEFAULT_MODEL)


def backend_is_fake() -> bool:
    return os.environ.get("FINOPS_BACKEND", "fake") == "fake"


def load_settings() -> Settings:
    override = _override.get()
    if override is not None:
        return override
    if backend_is_fake():
        return make_settings(
            os.environ.get("FINOPS_CUSTOMER_PROJECT_ID", "fake-project-0001"),
            os.environ.get("FINOPS_CUSTOMER_SA_EMAIL", ""),
            os.environ.get("FINOPS_BILLING_TABLE", "fake-project-0001.billing.gcp_billing_export_v1_fake"),
        )
    return make_settings(
        os.environ["FINOPS_CUSTOMER_PROJECT_ID"],
        os.environ["FINOPS_CUSTOMER_SA_EMAIL"],
        os.environ["FINOPS_BILLING_TABLE"],
    )
