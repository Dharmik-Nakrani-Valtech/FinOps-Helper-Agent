from django.db import models


class Access(models.Model):
    """Holds the app's custom permissions only; it has no table (managed = False) and no rows.

    Roles (groups) in roles.py bundle these permissions. Superusers have all of them.
    """

    class Meta:
        managed = False
        default_permissions = ()
        permissions = [
            ("view_dashboard", "Can view the dashboard tabs (spend, recommendations, resources, metrics)"),
            ("use_chat", "Can use the AI chat (each question costs model calls)"),
            ("connect_project", "Can connect the app to a different GCP project"),
        ]


class SharedConnection(models.Model):
    """The project an administrator last connected. Users without a connection of their own (Viewers, for
    example, who cannot connect) use it. Single row, primary key 1; holds no secrets."""

    project_id = models.CharField(max_length=63)
    sa_email = models.CharField(max_length=128)
    billing_table = models.CharField(max_length=255)
    updated_by = models.CharField(max_length=150, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
