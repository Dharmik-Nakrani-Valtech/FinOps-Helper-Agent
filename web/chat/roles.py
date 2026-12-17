"""Roles are plain Django groups bundling permissions. They are created after migrations and never overwritten:
if an administrator edits a role's permissions later, a restart keeps that edit."""

from __future__ import annotations

from typing import Any

from django.apps import apps as global_apps
from django.contrib.auth.management import create_permissions
from django.contrib.auth.models import Group, Permission
from django.db import DEFAULT_DB_ALIAS

VIEWER = "Viewer"
ANALYST = "Analyst"
ADMINISTRATOR = "Administrator"

ROLE_PERMISSIONS: dict[str, list[str]] = {
    # Read the dashboard tabs only; no model calls, cannot change the connected project.
    VIEWER: ["chat.view_dashboard"],
    # Viewer plus the AI chat (which costs model calls) and triaging findings (owner, status, accepted risk).
    ANALYST: ["chat.view_dashboard", "chat.use_chat", "chat.triage_findings"],
    # Analyst plus connecting projects and managing non-superuser accounts (needs "staff status" to open /admin/).
    ADMINISTRATOR: [
        "chat.view_dashboard",
        "chat.use_chat",
        "chat.connect_project",
        "chat.triage_findings",
        "auth.view_user",
        "auth.add_user",
        "auth.change_user",
        "auth.delete_user",
    ],
}
ROLE_NAMES = tuple(ROLE_PERMISSIONS)


def _permission(dotted: str) -> Permission:
    app_label, codename = dotted.split(".")
    return Permission.objects.get(content_type__app_label=app_label, codename=codename)


def ensure_roles(sender: Any = None, using: str = DEFAULT_DB_ALIAS, **kwargs: Any) -> None:
    """post_migrate handler: create each role with its permissions the first time only."""
    # Permissions are created by their own post_migrate handlers; make sure they exist before we look them up.
    for label in ("auth", "chat"):
        create_permissions(global_apps.get_app_config(label), verbosity=0, using=using)
    for name, codes in ROLE_PERMISSIONS.items():
        group, created = Group.objects.using(using).get_or_create(name=name)
        if created:
            group.permissions.set([_permission(code) for code in codes])
