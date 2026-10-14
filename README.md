# FinOps Helper (PoC)

Natural-language GCP cost questions answered from BigQuery Billing Export data. Read-only, impersonation-based, fixed parameterized SQL (the LLM never writes SQL).

## Local dev (Phase 2)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest; .venv\Scripts\ruff check .; .venv\Scripts\mypy
```

### Run the agent with the fake backend

```powershell
$env:FINOPS_BACKEND = "fake"
.venv\Scripts\adk web agent      # opens the ADK dev UI; needs Gemini access configured per ADK docs
```

### Point at a sandbox dataset

Environment variables (placeholders; never commit real values):

| Variable | Meaning |
|---|---|
| `FINOPS_BACKEND` | `fake` (default) or `bigquery` |
| `FINOPS_CUSTOMER_PROJECT_ID` | `<CUSTOMER_PROJECT_ID>`, runs the query jobs |
| `FINOPS_CUSTOMER_SA_EMAIL` | read-only SA created by `terraform/modules/customer_onboarding` |
| `FINOPS_BILLING_TABLE` | `<project>.<dataset>.<table>` of the standard usage cost export |
| `FINOPS_MAX_BYTES_BILLED` | per-query cap, default 5 GiB |
| `FINOPS_MODEL` | Gemini model id |
| `FINOPS_RECOMMENDER_LOCATIONS` | Comma-separated zones/regions to query for recommendations, e.g. `<ZONE>,<REGION>` (required for `bigquery` backend) |

Locally, run `gcloud auth application-default login` as a user granted tokenCreator on the read-only SA. No key files.

### Run the web app locally (fake backend)

```powershell
$env:DJANGO_DEBUG = "1"; $env:FINOPS_BACKEND = "fake"
cd web
..\.venv\Scripts\python manage.py migrate
..\.venv\Scripts\python manage.py createsuperuser   # local user for the login page
$env:PYTHONPATH = "..\agent"; ..\.venv\Scripts\python manage.py runserver
```
Open http://127.0.0.1:8000, sign in, and chat. The chat needs Gemini access (ADK docs); `POST /api/onboard` and `POST /api/chat` require login and the CSRF token. With `docker compose up --build` (needs `DEV_PASSWORD` in your shell) the same app runs on :8080.

### API
- `POST /api/onboard` `{project_id, sa_email, billing_table}`: impersonates the SA and runs a dry-run query; stores nothing secret.
- `POST /api/chat` `{message}` (max 1000 chars): returns `{answer, sources[]}`.
- Deploy: `terraform/modules/platform` (Cloud Run, Artifact Registry, platform SA); image push is automated in Phase 5.

## Layout
See `terraform/modules/customer_onboarding/README.md` for the onboarding checklist and `docs/ASSUMPTIONS.md` for VERIFY items.
