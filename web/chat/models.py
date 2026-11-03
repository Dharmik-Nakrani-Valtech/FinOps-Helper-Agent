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
