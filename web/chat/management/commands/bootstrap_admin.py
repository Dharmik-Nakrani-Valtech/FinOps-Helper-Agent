"""Create or refresh the first superuser from DJANGO_SUPERUSER_* (password from Secret Manager, never baked in).

The password hash uses a salt derived from SECRET_KEY and the username instead of a random one. The user
database is ephemeral (SQLite in /tmp), so every new Cloud Run instance recreates this user; with a random salt
each instance would get a different hash, and Django would reject every session issued by another instance
(session auth hashes are derived from the password hash). With a fixed salt the hash is identical everywhere
for as long as the secret key and password stay the same, so a login survives restarts and scale-out.
"""

import hashlib
import os

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand


def deterministic_salt(username: str) -> str:
    """Alphanumeric salt, unique per secret key and username (a salt need not be secret)."""
    return hashlib.sha256(f"{settings.SECRET_KEY}:{username}".encode()).hexdigest()[:22]


class Command(BaseCommand):
    """Create or update the first administrator account."""

    help = "Create or update the first superuser from DJANGO_SUPERUSER_USERNAME / _PASSWORD (idempotent)."

    def handle(self, *args: object, **options: object) -> None:
        username = os.environ.get("DJANGO_SUPERUSER_USERNAME", "")
        password = os.environ.get("DJANGO_SUPERUSER_PASSWORD", "")
        if not username or not password:
            self.stdout.write("DJANGO_SUPERUSER_USERNAME/PASSWORD not set; no bootstrap user created.")
            return
        user_model = get_user_model()
        _, created = user_model.objects.update_or_create(
            username=username,
            defaults={
                "email": os.environ.get("DJANGO_SUPERUSER_EMAIL", "admin@example.invalid"),
                "password": make_password(password, salt=deterministic_salt(username)),
                "is_staff": True,
                "is_superuser": True,
                "is_active": True,
            },
        )
        self.stdout.write(f"Bootstrap user '{username}' {'created' if created else 'updated'}.")
