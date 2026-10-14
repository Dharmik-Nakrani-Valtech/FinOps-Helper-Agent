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

## Layout
See `terraform/modules/customer_onboarding/README.md` for the onboarding checklist and `docs/ASSUMPTIONS.md` for VERIFY items.
