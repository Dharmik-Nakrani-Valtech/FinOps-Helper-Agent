"""Runtime settings loaded from environment variables (see .env.example)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

PROJECT_ID_RE = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
SA_EMAIL_RE = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z][a-z0-9-]{4,28}[a-z0-9]\.iam\.gserviceaccount\.com$")
# <project>.<dataset>.<table>; the only identifier ever substituted into SQL, so it is strictly validated.
TABLE_RE = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]\.[A-Za-z0-9_]{1,100}\.[A-Za-z0-9_]{1,100}$")

LOCATION_RE = re.compile(r"^(global|[a-z]+-[a-z]+[0-9](-[a-z])?)$")

DEFAULT_MAX_BYTES_BILLED = 5 * 1024**3  # 5 GiB hard cap per query


@dataclass(frozen=True)
class Settings:
    backend: str  # "bigquery" or "fake"
    customer_project_id: str
    customer_sa_email: str
    billing_table: str
    max_bytes_billed: int
    model: str
    recommender_locations: tuple[str, ...]


def load_settings() -> Settings:
    backend = os.environ.get("FINOPS_BACKEND", "fake")
    if backend not in {"bigquery", "fake"}:
        raise ValueError("FINOPS_BACKEND must be 'bigquery' or 'fake'")
    if backend == "fake":
        project = os.environ.get("FINOPS_CUSTOMER_PROJECT_ID", "fake-project-0001")
        sa = os.environ.get("FINOPS_CUSTOMER_SA_EMAIL", "")
        table = os.environ.get("FINOPS_BILLING_TABLE", "fake-project-0001.billing.gcp_billing_export_v1_fake")
    else:
        project = os.environ["FINOPS_CUSTOMER_PROJECT_ID"]
        sa = os.environ["FINOPS_CUSTOMER_SA_EMAIL"]
        table = os.environ["FINOPS_BILLING_TABLE"]
        if not SA_EMAIL_RE.match(sa):
            raise ValueError("FINOPS_CUSTOMER_SA_EMAIL is not a valid service account email")
    if not PROJECT_ID_RE.match(project):
        raise ValueError("FINOPS_CUSTOMER_PROJECT_ID is not a valid project ID")
    if not TABLE_RE.match(table):
        raise ValueError("FINOPS_BILLING_TABLE must look like <project>.<dataset>.<table>")
    default_locs = "us-central1-a,us-central1" if backend == "fake" else ""
    raw_locs = os.environ.get("FINOPS_RECOMMENDER_LOCATIONS", default_locs)
    locations = tuple(x.strip() for x in raw_locs.split(",") if x.strip())
    if not all(LOCATION_RE.match(x) for x in locations):
        raise ValueError("FINOPS_RECOMMENDER_LOCATIONS must be comma-separated GCP regions/zones")
    return Settings(
        backend=backend,
        customer_project_id=project,
        customer_sa_email=sa,
        billing_table=table,
        max_bytes_billed=int(os.environ.get("FINOPS_MAX_BYTES_BILLED", DEFAULT_MAX_BYTES_BILLED)),
        model=os.environ.get("FINOPS_MODEL", "gemini-2.5-flash"),
        recommender_locations=locations,
    )
