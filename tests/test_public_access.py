"""Hardening for a Cloud Run URL that is reachable from the internet: sign-in lockout, one protected login,
password strength, and a direct HTTPS sign-in (no proxy, no extra CSRF configuration)."""

from unittest.mock import patch
from urllib.parse import quote

import pytest
from chat.login import LOCK_SECONDS, MAX_FAILURES
from chat.roles import ADMINISTRATOR
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client

GOOD = "a-long-passphrase-for-tests"  # noqa: S105


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def alice(db):
    return get_user_model().objects.create_user("alice", password=GOOD)


def sign_in(client: Client, username: str, password: str, **extra):
    return client.post("/accounts/login/", {"username": username, "password": password}, **extra)


def fail_times(client: Client, username: str, n: int) -> None:
    for _ in range(n):
        assert sign_in(client, username, "wrong-password").status_code == 200  # form re-shown with an error


# ---- lockout


def test_correct_password_works_before_any_failures(alice):
    r = sign_in(Client(), "alice", GOOD)
    assert r.status_code == 302 and r.url == "/"


def test_locks_after_max_failures_even_for_the_right_password(alice):
    client = Client()
    fail_times(client, "alice", MAX_FAILURES)
    r = sign_in(client, "alice", GOOD)
    assert r.status_code == 429
    assert "Too many failed sign-in attempts" in r.content.decode()
    assert client.get("/").status_code == 302  # not signed in


def test_message_says_how_long_to_wait(alice):
    client = Client()
    fail_times(client, "alice", MAX_FAILURES)
    assert f"{LOCK_SECONDS // 60} minutes" in sign_in(client, "alice", GOOD).content.decode()


def test_no_password_check_is_made_while_locked(alice):
    client = Client()
    fail_times(client, "alice", MAX_FAILURES)
    with patch("django.contrib.auth.forms.authenticate") as authenticate:
        assert sign_in(client, "alice", GOOD).status_code == 429
    authenticate.assert_not_called()


def test_just_under_the_limit_is_still_allowed_and_success_resets_the_counter(alice):
    client = Client()
    fail_times(client, "alice", MAX_FAILURES - 1)
    assert sign_in(client, "alice", GOOD).status_code == 302
    client.post("/accounts/logout/")
    fail_times(client, "alice", MAX_FAILURES - 1)  # would be locked if the counter had not been reset
    assert sign_in(client, "alice", GOOD).status_code == 302


def test_the_lock_is_per_username(alice, db):
    get_user_model().objects.create_user("bob", password=GOOD)
    client = Client()
    fail_times(client, "alice", MAX_FAILURES)
    assert sign_in(client, "alice", GOOD).status_code == 429
    assert sign_in(client, "bob", GOOD).status_code == 302


def test_the_lock_ignores_letter_case_of_the_username(alice):
    client = Client()
    fail_times(client, "ALICE", 3)
    fail_times(client, "Alice", MAX_FAILURES - 3)
    assert sign_in(client, "alice", GOOD).status_code == 429


def test_the_lock_ends_when_the_window_expires(alice):
    client = Client()
    fail_times(client, "alice", MAX_FAILURES)
    assert sign_in(client, "alice", GOOD).status_code == 429
    cache.clear()  # stands in for LOCK_SECONDS passing
    assert sign_in(client, "alice", GOOD).status_code == 302


def test_unknown_usernames_are_throttled_too(db):
    client = Client()
    fail_times(client, "nobody-here", MAX_FAILURES)
    assert sign_in(client, "nobody-here", "x").status_code == 429


# ---- one protected login for the app and /admin/


def test_admin_login_url_redirects_to_the_protected_login(db):
    r = Client().get("/admin/login/", {"next": "/admin/auth/user/"})
    assert r.status_code == 302
    assert r.url == f"/accounts/login/?next={quote('/admin/auth/user/', safe='')}"


@pytest.mark.parametrize("evil", ["https://evil.example/", "//evil.example/x", "javascript:alert(1)"])
def test_admin_login_redirect_rejects_open_redirects(db, evil):
    r = Client().get("/admin/login/", {"next": evil})
    assert r.url == f"/accounts/login/?next={quote('/admin/', safe='')}"


def test_unauthenticated_admin_visit_ends_at_the_protected_login(db):
    r = Client().get("/admin/", follow=True)
    assert r.redirect_chain[-1][0].startswith("/accounts/login/") and r.status_code == 200


def test_admin_login_attempts_count_toward_the_same_lockout(alice):
    client = Client()
    fail_times(client, "alice", MAX_FAILURES)  # via the one login form
    assert client.get("/admin/login/", follow=True).status_code == 200
    assert sign_in(client, "alice", GOOD).status_code == 429


def test_a_staff_administrator_signs_in_and_lands_on_the_admin(db):
    user = get_user_model().objects.create_user("boss", password=GOOD, is_staff=True)
    user.groups.add(Group.objects.get(name=ADMINISTRATOR))
    client = Client()
    r = client.get("/admin/auth/user/", follow=True)
    assert r.redirect_chain[-1][0].startswith("/accounts/login/")
    r = client.post(r.redirect_chain[-1][0], {"username": "boss", "password": GOOD})
    assert r.status_code == 302 and r.url == "/admin/auth/user/"
    assert client.get("/admin/auth/user/").status_code == 200


# ---- password strength (applies to passwords set through the admin)


@pytest.mark.parametrize("weak", ["short", "password1234", "123456789012"])
def test_weak_passwords_are_rejected(alice, weak):
    with pytest.raises(ValidationError):
        validate_password(weak, user=alice)


def test_a_strong_passphrase_is_accepted(alice):
    validate_password("correct horse battery staple 42", user=alice)


def test_the_admin_add_user_form_rejects_a_weak_password(db):
    root = get_user_model().objects.create_superuser("root", password=GOOD)
    client = Client()
    client.force_login(root)
    r = client.post("/admin/auth/user/add/", {"username": "newbie", "password1": "short", "password2": "short"})
    assert r.status_code == 200 and not get_user_model().objects.filter(username="newbie").exists()


# ---- direct HTTPS access, as at the Cloud Run URL


def test_direct_https_sign_in_needs_no_proxy_or_extra_csrf_origin(alice, settings):
    settings.ALLOWED_HOSTS = [".run.app", "testserver"]  # what the deployment sets (Terraform allowed_hosts)
    host = "finops-helper-example-ew.a.run.app"
    client = Client(enforce_csrf_checks=True)
    page = client.get("/accounts/login/", secure=True, HTTP_HOST=host)
    assert page.status_code == 200
    token = client.cookies["csrftoken"].value
    r = client.post(
        "/accounts/login/",
        {"username": "alice", "password": GOOD, "csrfmiddlewaretoken": token},
        secure=True,
        HTTP_HOST=host,
        HTTP_ORIGIN=f"https://{host}",
        HTTP_X_FORWARDED_PROTO="https",
    )
    assert r.status_code == 302 and r.url == "/"


def test_a_cross_site_origin_is_still_rejected(alice, settings):
    settings.ALLOWED_HOSTS = [".run.app", "testserver"]
    client = Client(enforce_csrf_checks=True)
    client.get("/accounts/login/", secure=True, HTTP_HOST="finops-helper-example-ew.a.run.app")
    token = client.cookies["csrftoken"].value
    r = client.post(
        "/accounts/login/",
        {"username": "alice", "password": GOOD, "csrfmiddlewaretoken": token},
        secure=True,
        HTTP_HOST="finops-helper-example-ew.a.run.app",
        HTTP_ORIGIN="https://evil.example",
    )
    assert r.status_code == 403
