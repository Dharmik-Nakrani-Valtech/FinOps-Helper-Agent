from django.apps import AppConfig
from django.db.models.signals import post_migrate


class ChatConfig(AppConfig):
    """Chat app setup."""

    name = "chat"

    def ready(self) -> None:
        """Create the three roles once Django has started."""
        from .roles import ensure_roles

        post_migrate.connect(ensure_roles, sender=self, dispatch_uid="finops_ensure_roles")
