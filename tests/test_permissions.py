"""Roles (Viewer, Analyst, Administrator), permission enforcement on the API and the page, and the hardened admin."""

from unittest.mock import patch

import pytest
from chat import agent_client, views
from chat.admin import FinOpsUserAdmin
from chat.roles import ADMINISTRATOR, ANALYST, ROLE_NAMES, ROLE_PERMISSIONS, VIEWER
from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, RequestFactory

from fakes import installed_fakes

PASSWORD = "pw-for-tests-only"  # noqa: S105
CONNECTED = {"ok": True, "step": "dry_run_query", "message": "ok"}
ONBOARD = {
    "project_id": "demo-sandbox-0001",
    "sa_email": "finops-ro@demo-sandbox-0001.iam.gserviceaccount.com",
    "billing_table": "demo-sandbox-0001.billing.gcp_billing_export_v1_x",
}
DEFAULT = {
    "FINOPS_DEFAULT_PROJECT_ID": ONBOARD["project_id"],
    "FINOPS_DEFAULT_SA_EMAIL": ONBOARD["sa_email"],
    "FINOPS_DEFAULT_BILLING_TABLE": ONBOARD["billing_table"],
}
DASHBOARD_URLS = [
    "/api/dashboard/spend",
    "/api/dashboard/trend",
    "/api/dashboard/resources",
    "/api/dashboard/inventory",
    "/api/dashboard/metrics",
    "/api/dashboard/checks",
    "/api/recommendations",
]


@pytest.fixture(autouse=True)
def _fake_gcp(monkeypatch):
    for key, value in DEFAULT.items():
        monkeypatch.setenv(key, value)  # a connected deployment, so permissions are the only gate
    monkeypatch.setenv("FINOPS_RECOMMENDER_LOCATIONS", "us-central1-a")
    with installed_fakes():
        yield


def make_client(db, name: str, role: str | None = None, **flags) -> Client:
    user = get_user_model().objects.create_user(name, password=PASSWORD, **flags)
    if role:
        user.groups.add(Group.objects.get(name=role))
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    return client


def post(client: Client, url: str, data: dict):
    client.get("/")
    return client.post(url, data, content_type="application/json", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value)


# ---- roles exist and carry the right permissions


def test_the_three_roles_exist_with_their_permissions(db):
    assert ROLE_NAMES == (VIEWER, ANALYST, ADMINISTRATOR)
    for name, codes in ROLE_PERMISSIONS.items():
        have = {f"{p.content_type.app_label}.{p.codename}" for p in Group.objects.get(name=name).permissions.all()}
        assert have == set(codes), name


def test_roles_are_not_overwritten_when_they_already_exist(db):
    from chat.roles import ensure_roles

    viewer = Group.objects.get(name=VIEWER)
    viewer.permissions.clear()  # an administrator customised the role
    ensure_roles()
    assert viewer.permissions.count() == 0


def test_viewer_cannot_gain_chat_or_connect_through_the_role_definition(db):
    assert "chat.use_chat" not in ROLE_PERMISSIONS[VIEWER] and "chat.connect_project" not in ROLE_PERMISSIONS[VIEWER]
    assert "chat.connect_project" not in ROLE_PERMISSIONS[ANALYST]


# ---- API enforcement


@pytest.mark.parametrize("url", DASHBOARD_URLS)
def test_viewer_can_read_every_dashboard_endpoint(db, url):
    assert make_client(db, "v", VIEWER).get(url).status_code == 200


@pytest.mark.parametrize("url", DASHBOARD_URLS)
def test_user_without_a_role_gets_nothing(db, url):
    r = make_client(db, "nobody").get(url)
    assert r.status_code == 403 and "permission" in r.json()["detail"].lower()


def test_viewer_cannot_chat_or_connect(db):
    client = make_client(db, "v", VIEWER)
    with patch.object(views.agent_client, "ask") as ask:
        assert post(client, "/api/chat", {"message": "hi"}).status_code == 403
        assert post(client, "/api/onboard", ONBOARD).status_code == 403
    ask.assert_not_called()  # no model call is made for a forbidden request


def test_analyst_can_chat_but_not_connect(db):
    client = make_client(db, "a", ANALYST)
    with patch.object(views.agent_client, "ask", return_value=agent_client.Answer(text="ok")):
        assert post(client, "/api/chat", {"message": "hi"}).status_code == 200
    assert post(client, "/api/onboard", ONBOARD).status_code == 403


def test_administrator_can_connect_and_chat(db):
    client = make_client(db, "adm", ADMINISTRATOR)
    with patch.object(views, "check_connectivity", return_value=CONNECTED):
        assert post(client, "/api/onboard", ONBOARD).status_code == 200
    with patch.object(views.agent_client, "ask", return_value=agent_client.Answer(text="ok")):
        assert post(client, "/api/chat", {"message": "hi"}).status_code == 200


def test_superuser_has_every_permission(db):
    client = make_client(db, "root", is_superuser=True, is_staff=True)
    assert client.get("/api/dashboard/spend").status_code == 200
    with patch.object(views, "check_connectivity", return_value=CONNECTED):
        assert post(client, "/api/onboard", ONBOARD).status_code == 200


def test_anonymous_still_cannot_reach_anything(db):
    for url in DASHBOARD_URLS:
        assert Client().get(url).status_code in (401, 403)


# ---- the page shows only what the role allows

TAB_BUTTONS = {
    "overview": 'data-tab="overview"',
    "recs": 'data-tab="recs"',
    "resources": 'data-tab="resources"',
    "metrics": 'data-tab="metrics"',
    "chat": 'data-tab="chat"',
    "connection": 'data-tab="connection"',
}


def tabs_in(html: str) -> set[str]:
    return {name for name, marker in TAB_BUTTONS.items() if f'<button role="tab" id="tabbtn-{name}"' in html}


@pytest.mark.parametrize(
    ("role", "tabs"),
    [
        (VIEWER, {"overview", "recs", "resources", "metrics"}),
        (ANALYST, {"overview", "recs", "resources", "metrics", "chat"}),
        (ADMINISTRATOR, {"overview", "recs", "resources", "metrics", "chat", "connection"}),
    ],
)
def test_each_role_sees_only_its_tabs(db, role, tabs):
    html = make_client(db, "u", role).get("/").content.decode()
    assert tabs_in(html) == tabs
    assert 'data-start="overview"' in html and "No access yet" not in html


def test_user_without_a_role_sees_a_no_access_notice_and_no_tabs(db):
    html = make_client(db, "nobody").get("/").content.decode()
    assert tabs_in(html) == set() and "No access yet" in html and 'data-start=""' in html


def test_admin_tab_links_to_the_admin_panel_for_staff_only(db):
    staff = make_client(db, "s", ADMINISTRATOR, is_staff=True).get("/").content.decode()
    assert 'href="/admin/"' in staff and "Admin" in staff
    plain = make_client(db, "p", ADMINISTRATOR).get("/").content.decode()
    assert 'id="tab-admin"' not in plain


def test_administrator_without_a_connection_starts_on_connection_tab(db, monkeypatch):
    for key in DEFAULT:
        monkeypatch.delenv(key)
    html = make_client(db, "adm", ADMINISTRATOR).get("/").content.decode()
    assert 'data-start="connection"' in html
    viewer = make_client(db, "v", VIEWER).get("/").content.decode()
    assert 'data-start="overview"' in viewer  # a viewer cannot connect, so the dashboard explains what is missing


# ---- the hardened admin


def admin_request(user):
    request = RequestFactory().get("/admin/auth/user/")
    request.user = user
    return request


def test_administrator_role_can_open_the_user_list_but_a_viewer_cannot(db):
    adm = make_client(db, "adm", ADMINISTRATOR, is_staff=True)
    assert adm.get("/admin/auth/user/").status_code == 200
    viewer = make_client(db, "v", VIEWER, is_staff=True)
    assert viewer.get("/admin/auth/user/").status_code == 403


def test_administrator_cannot_manage_groups_or_permissions_directly(db):
    adm = make_client(db, "adm", ADMINISTRATOR, is_staff=True)
    assert adm.get("/admin/auth/group/").status_code == 403


def test_administrator_does_not_see_superusers(db, django_user_model):
    django_user_model.objects.create_superuser("root", password=PASSWORD)
    adm = get_user_model().objects.create_user("adm", password=PASSWORD, is_staff=True)
    adm.groups.add(Group.objects.get(name=ADMINISTRATOR))
    model_admin = FinOpsUserAdmin(get_user_model(), site)
    names = set(model_admin.get_queryset(admin_request(adm)).values_list("username", flat=True))
    assert "root" not in names and "adm" in names
    root = get_user_model().objects.get(username="root")
    assert "root" in set(model_admin.get_queryset(admin_request(root)).values_list("username", flat=True))


def test_administrator_cannot_set_superuser_or_individual_permissions(db):
    adm = get_user_model().objects.create_user("adm", password=PASSWORD, is_staff=True)
    adm.groups.add(Group.objects.get(name=ADMINISTRATOR))
    model_admin = FinOpsUserAdmin(get_user_model(), site)
    readonly = model_admin.get_readonly_fields(admin_request(adm))
    assert "is_superuser" in readonly and "user_permissions" in readonly
    root = get_user_model().objects.create_superuser("root", password=PASSWORD)
    assert "is_superuser" not in model_admin.get_readonly_fields(admin_request(root))


def test_escalation_attempt_through_the_form_is_ignored(db):
    target = get_user_model().objects.create_user("target", password=PASSWORD)
    adm = get_user_model().objects.create_user("adm", password=PASSWORD, is_staff=True)
    adm.groups.add(Group.objects.get(name=ADMINISTRATOR))
    client = Client()
    client.force_login(adm)
    url = f"/admin/auth/user/{target.pk}/change/"
    r = client.post(
        url,
        {
            "username": "target",
            "is_active": "on",
            "is_superuser": "on",
            "date_joined_0": "2026-01-01",
            "date_joined_1": "00:00:00",
        },
    )
    assert r.status_code in (200, 302)
    target.refresh_from_db()
    assert target.is_superuser is False


def test_group_choices_are_limited_to_the_three_roles(db):
    Group.objects.create(name="Secret extras")
    adm = get_user_model().objects.create_user("adm", password=PASSWORD, is_staff=True)
    adm.groups.add(Group.objects.get(name=ADMINISTRATOR))
    model_admin = FinOpsUserAdmin(get_user_model(), site)
    field = model_admin.formfield_for_manytomany(get_user_model()._meta.get_field("groups"), admin_request(adm))
    assert set(field.queryset.values_list("name", flat=True)) == set(ROLE_NAMES)


def test_nobody_can_delete_their_own_account_in_the_admin(db):
    adm = get_user_model().objects.create_user("adm", password=PASSWORD, is_staff=True)
    adm.groups.add(Group.objects.get(name=ADMINISTRATOR))
    model_admin = FinOpsUserAdmin(get_user_model(), site)
    assert model_admin.has_delete_permission(admin_request(adm), adm) is False
    other = get_user_model().objects.create_user("other", password=PASSWORD)
    assert model_admin.has_delete_permission(admin_request(adm), other) is True


def test_adding_a_user_to_administrator_grants_staff_status(db):
    adm = Client()  # the admin form post below is not what this test checks CSRF for
    user = get_user_model().objects.create_user("adm", password=PASSWORD, is_staff=True)
    user.groups.add(Group.objects.get(name=ADMINISTRATOR))
    adm.force_login(user)
    target = get_user_model().objects.create_user("newadmin", password=PASSWORD)
    admin_group = Group.objects.get(name=ADMINISTRATOR)
    r = adm.post(
        f"/admin/auth/user/{target.pk}/change/",
        {
            "username": "newadmin",
            "is_active": "on",
            "groups": [admin_group.pk],
            "date_joined_0": "2026-01-01",
            "date_joined_1": "00:00:00",
        },
    )
    assert r.status_code in (200, 302)
    target.refresh_from_db()
    assert target.groups.filter(name=ADMINISTRATOR).exists() and target.is_staff is True


def test_user_list_shows_roles(db):
    get_user_model().objects.create_superuser("root", password=PASSWORD)
    make_client(db, "v", VIEWER)
    make_client(db, "none")
    root = Client()
    root.login(username="root", password=PASSWORD)
    html = root.get("/admin/auth/user/").content.decode()
    assert "superuser" in html and "Viewer" in html and "no access" in html


def test_only_administrators_change_rule_settings_but_viewers_read_them(db):
    viewer = make_client(db, "v-rules", VIEWER)
    assert viewer.get("/api/rule-settings").status_code == 200
    viewer.get("/")
    r = viewer.put(
        "/api/rule-settings",
        {"overrides": {"spike_pct": 5}},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=viewer.cookies["csrftoken"].value,
    )
    assert r.status_code == 403
