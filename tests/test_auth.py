from unittest.mock import MagicMock, patch

import pytest

from finops_agent import auth


def test_impersonation_sets_scopes_and_lifetime():
    with (
        patch.object(auth.google.auth, "default", return_value=(MagicMock(), "p")),
        patch.object(auth.impersonated_credentials, "Credentials") as creds,
    ):
        auth.get_impersonated_credentials("ro@demo-sandbox-0001.iam.gserviceaccount.com")
    kwargs = creds.call_args.kwargs
    assert kwargs["target_scopes"] == [auth.BIGQUERY_SCOPE]
    assert kwargs["lifetime"] == auth.DEFAULT_LIFETIME_S
    assert kwargs["target_principal"].startswith("ro@")


@pytest.mark.parametrize("lifetime", [0, 3601])
def test_rejects_bad_lifetime(lifetime):
    with pytest.raises(ValueError):
        auth.get_impersonated_credentials("ro@demo-sandbox-0001.iam.gserviceaccount.com", lifetime_s=lifetime)
