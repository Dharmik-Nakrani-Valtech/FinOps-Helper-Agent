"""User management at /admin/, hardened so a delegated Administrator cannot grant themselves more than they have."""

from typing import Any

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.db.models import QuerySet
from django.forms import ModelMultipleChoiceField
from django.http import HttpRequest

from .roles import ADMINISTRATOR, ROLE_NAMES

User = get_user_model()

admin.site.site_header = "FinOps Helper administration"
admin.site.site_title = "FinOps Helper admin"
admin.site.index_title = "Users and access"

admin.site.unregister(User)


@admin.register(User)
class FinOpsUserAdmin(UserAdmin):
    list_display = ("username", "email", "roles", "is_active", "is_staff", "last_login")
    list_filter = ("is_active", "is_staff", "groups")

    def get_queryset(self, request: HttpRequest) -> QuerySet[Any]:
        qs = super().get_queryset(request).prefetch_related("groups")
        # Only superusers can see or touch superuser accounts.
        return qs if request.user.is_superuser else qs.filter(is_superuser=False)

    @admin.display(description="Role")
    def roles(self, obj: Any) -> str:
        if obj.is_superuser:
            return "superuser"
        return ", ".join(g.name for g in obj.groups.all()) or "no access"

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> Any:
        readonly = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser:
            # No self-promotion: superuser flag and individual permissions stay with superusers.
            readonly += ["is_superuser", "user_permissions"]
        return readonly

    def formfield_for_manytomany(self, db_field: Any, request: HttpRequest, **kwargs: Any) -> Any:
        field = super().formfield_for_manytomany(db_field, request, **kwargs)
        if db_field.name == "groups" and not request.user.is_superuser and isinstance(field, ModelMultipleChoiceField):
            field.queryset = field.queryset.filter(name__in=ROLE_NAMES)  # only the three roles can be assigned
        return field

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        if obj is not None and obj.pk == request.user.pk:
            return False  # nobody deletes their own account here
        return super().has_delete_permission(request, obj)

    def save_related(self, request: HttpRequest, form: Any, formsets: Any, change: bool) -> None:
        super().save_related(request, form, formsets, change)
        user = form.instance
        # An Administrator can only use /admin/ with staff status, so grant it with the role.
        if not user.is_staff and user.groups.filter(name=ADMINISTRATOR).exists():
            user.is_staff = True
            user.save(update_fields=["is_staff"])
