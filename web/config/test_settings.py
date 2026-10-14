"""Settings for the test suite: debug on, in-memory database."""

import os

os.environ.setdefault("DJANGO_DEBUG", "1")
os.environ.setdefault("FINOPS_BACKEND", "fake")

from .settings import *  # noqa: E402, F403

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
