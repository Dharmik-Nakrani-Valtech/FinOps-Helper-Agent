import os

# Must be set before Django settings are imported.
os.environ.setdefault("DJANGO_DEBUG", "1")
os.environ.setdefault("FINOPS_BACKEND", "fake")
