"""Service account impersonation. No static keys, no key files."""

from __future__ import annotations

import google.auth
from google.auth import impersonated_credentials

BIGQUERY_SCOPE = "https://www.googleapis.com/auth/bigquery"
CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
DEFAULT_SCOPES = (BIGQUERY_SCOPE,)
DEFAULT_LIFETIME_S = 900
MAX_LIFETIME_S = 3600  # default ceiling for impersonated tokens; longer needs an org policy change


def get_impersonated_credentials(
    target_sa_email: str,
    scopes: tuple[str, ...] = DEFAULT_SCOPES,
    lifetime_s: int = DEFAULT_LIFETIME_S,
) -> impersonated_credentials.Credentials:
    """Impersonate the customer read-only SA from the platform identity (ADC).

    Source credentials come from Application Default Credentials: the platform SA on Cloud Run,
    or `gcloud auth application-default login` locally (that user needs tokenCreator on the target).
    """
    if not target_sa_email:
        raise ValueError("target_sa_email is required")
    if not 1 <= lifetime_s <= MAX_LIFETIME_S:
        raise ValueError(f"lifetime_s must be between 1 and {MAX_LIFETIME_S}")
    if not scopes:
        raise ValueError("at least one scope is required")
    source, _ = google.auth.default(scopes=[CLOUD_PLATFORM_SCOPE])
    return impersonated_credentials.Credentials(  # type: ignore[no-untyped-call]
        source_credentials=source,
        target_principal=target_sa_email,
        target_scopes=list(scopes),
        lifetime=lifetime_s,
    )
