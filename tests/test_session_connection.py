"""Sessions that survive restarts, the 24 h session age, and the deployment's default (pre-connected) project."""

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client

from fakes import installed_fakes

PASSWORD = "pw-for-tests-only"  # noqa: S105
DEFAULT = {
    "FINOPS_DEFAULT_PROJECT_ID": "demo-sandbox-0001",
    "FINOPS_DEFAULT_SA_EMAIL": "finops-ro@demo-sandbox-0001.iam.gserviceaccount.com",
    "FINOPS_DEFAULT_BILLING_TABLE": "demo-sandbox-0001.billing.gcp_billing_export_v1_x",
}


@pytest.fixture(autouse=True)
def _fake_gcp():
    with installed_fakes():
        yield


@pytest.fixture
def admin_env(monkeypatch):
    monkeypatch.setenv("DJANGO_SUPERUSER_USERNAME", "admin")
    monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", PASSWORD)


def login(client: Client) -> None:
    assert client.post("/accounts/login/", {"username": "admin", "password": PASSWORD}).status_code == 302


def is_signed_in(client: Client) -> bool:
    return client.get("/").status_code == 200


# ---- bootstrap_admin


def test_bootstrap_creates_a_working_superuser(db, admin_env):
    call_command("bootstrap_admin")
    user = get_user_model().objects.get(username="admin")
    assert user.is_staff and user.is_superuser and user.check_password(PASSWORD)
    login(Client())


def test_bootstrap_is_idempotent(db, admin_env):
    call_command("bootstrap_admin")
    first = get_user_model().objects.get(username="admin").password
    call_command("bootstrap_admin")
    assert get_user_model().objects.filter(username="admin").count() == 1
    assert get_user_model().objects.get(username="admin").password == first


def test_bootstrap_skips_without_credentials(db, monkeypatch):
    monkeypatch.delenv("DJANGO_SUPERUSER_USERNAME", raising=False)
    monkeypatch.delenv("DJANGO_SUPERUSER_PASSWORD", raising=False)
    call_command("bootstrap_admin")
    assert not get_user_model().objects.exists()


def test_session_hash_is_identical_after_the_database_is_recreated(db, admin_env):
    call_command("bootstrap_admin")
    before = get_user_model().objects.get(username="admin").get_session_auth_hash()
    call_command("flush", "--noinput")  # a new Cloud Run instance starts with an empty database
    call_command("bootstrap_admin")
    assert get_user_model().objects.get(username="admin").get_session_auth_hash() == before


def test_login_survives_a_restart_with_the_fix(db, admin_env):
    call_command("bootstrap_admin")
    client = Client()
    login(client)
    assert is_signed_in(client)
    call_command("flush", "--noinput")
    call_command("bootstrap_admin")
    assert is_signed_in(client)  # same cookie, brand-new database


def test_login_is_lost_on_restart_with_a_random_salt(db):
    """The original bug: createsuperuser hashes with a random salt, so a recreated user invalidates old sessions."""
    get_user_model().objects.create_superuser("admin", password=PASSWORD)
    client = Client()
    login(client)
    assert is_signed_in(client)
    call_command("flush", "--noinput")
    get_user_model().objects.create_superuser("admin", password=PASSWORD)
    assert not is_signed_in(client)


def test_a_different_secret_key_does_not_share_sessions(db, admin_env, settings):
    call_command("bootstrap_admin")
    before = get_user_model().objects.get(username="admin").password
    settings.SECRET_KEY = "another-secret-key-for-this-test-only"  # noqa: S105
    call_command("bootstrap_admin")
    assert get_user_model().objects.get(username="admin").password != before


# ---- session age


def test_session_lasts_24_hours_by_default(settings):
    assert settings.SESSION_COOKIE_AGE == 24 * 3600


def test_login_cookie_carries_the_24_hour_max_age(db, admin_env):
    call_command("bootstrap_admin")
    client = Client()
    r = client.post("/accounts/login/", {"username": "admin", "password": PASSWORD})
    assert r.cookies["sessionid"]["max-age"] == 24 * 3600


# ---- default connection


@pytest.fixture
def signed_in(db, admin_env):
    call_command("bootstrap_admin")
    client = Client()
    login(client)
    return client


def set_default(monkeypatch, **overrides):
    for key, value in {**DEFAULT, **overrides}.items():
        monkeypatch.setenv(key, value)


def test_without_a_default_the_user_must_connect(signed_in):
    assert signed_in.get("/api/dashboard/spend").status_code == 409
    assert 'data-start="connection"' in signed_in.get("/").content.decode()


def test_default_connection_works_without_connecting(signed_in, monkeypatch):
    set_default(monkeypatch)
    assert signed_in.get("/api/dashboard/spend").status_code == 200
    html = signed_in.get("/").content.decode()
    assert 'data-start="overview"' in html and "already connected to" in html and "demo-sandbox-0001" in html
    assert "<code>billing.gcp_billing_export_v1_x</code>" in html  # the configured dataset.table is visible


def test_default_connection_survives_signing_out_and_in_again(signed_in, monkeypatch):
    set_default(monkeypatch)
    signed_in.post("/accounts/logout/")
    assert signed_in.get("/api/dashboard/spend").status_code in (302, 401, 403)
    login(signed_in)
    assert signed_in.get("/api/dashboard/spend").status_code == 200  # nothing to reconnect


@pytest.mark.parametrize("missing", list(DEFAULT))
def test_partial_default_is_ignored(signed_in, monkeypatch, missing):
    set_default(monkeypatch, **{missing: ""})
    assert signed_in.get("/api/dashboard/spend").status_code == 409


def test_invalid_default_is_ignored_not_a_crash(signed_in, monkeypatch):
    set_default(monkeypatch, FINOPS_DEFAULT_SA_EMAIL="not-an-email")
    assert signed_in.get("/api/dashboard/spend").status_code == 409


def test_a_manual_connection_overrides_the_default(signed_in, monkeypatch):
    set_default(monkeypatch)
    default_source = signed_in.get("/api/dashboard/spend").json()["data_source"]
    session = signed_in.session
    session["customer"] = {
        "project_id": "other-project-0002",
        "sa_email": "finops-ro@other-project-0002.iam.gserviceaccount.com",
        "billing_table": "other-project-0002.billing.gcp_billing_export_v1_y",
    }
    session.save()
    signed_in.cookies["sessionid"] = session.session_key
    other_source = signed_in.get("/api/dashboard/spend").json()["data_source"]
    assert other_source != default_source
    assert "already connected to" not in signed_in.get("/").content.decode()


# ---- a connection made by an administrator is shared with users who cannot connect


ONBOARD = {
    "project_id": "demo-sandbox-0001",
    "sa_email": "finops-ro@demo-sandbox-0001.iam.gserviceaccount.com",
    "billing_table": "demo-sandbox-0001.billing.gcp_billing_export_v1_x",
}


def viewer_client() -> Client:
    from django.contrib.auth.models import Group

    user = get_user_model().objects.create_user("viewer", password=PASSWORD)
    user.groups.add(Group.objects.get(name="Viewer"))
    client = Client()
    client.force_login(user)
    return client


def test_a_viewer_sees_nothing_until_an_administrator_connects(signed_in):
    viewer = viewer_client()
    r = viewer.get("/api/dashboard/spend")
    assert r.status_code == 409 and "Ask an administrator" in r.json()["message"]


def test_a_viewer_can_use_the_project_an_administrator_connected(signed_in, monkeypatch):
    monkeypatch.setattr(
        "chat.views.check_connectivity", lambda s: {"ok": True, "step": "dry_run_query", "message": "ok"}
    )
    assert signed_in.post("/api/onboard", ONBOARD, content_type="application/json").status_code == 200
    viewer = viewer_client()
    assert viewer.get("/api/dashboard/spend").status_code == 200
    html = viewer.get("/").content.decode()
    assert 'data-start="overview"' in html and "already connected to" in html


def test_a_failed_connection_is_not_shared(signed_in, monkeypatch):
    monkeypatch.setattr(
        "chat.views.check_connectivity", lambda s: {"ok": False, "step": "dry_run_query", "message": "no"}
    )
    assert signed_in.post("/api/onboard", ONBOARD, content_type="application/json").status_code == 422
    assert viewer_client().get("/api/dashboard/spend").status_code == 409
