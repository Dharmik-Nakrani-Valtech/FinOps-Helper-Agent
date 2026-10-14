# FinOps Helper: working rules

- Read-only cloud access via service account impersonation or WIF. No static keys or JSON key files, ever.
- Never commit real secrets or project/org/billing IDs; use placeholders (`<CUSTOMER_PROJECT_ID>`, ...).
- The LLM never writes SQL: fixed templates in `agent/finops_agent/sql/`, query parameters, `usage_start_time` filter, `maximum_bytes_billed`.
- Tools are narrow, typed (Pydantic), return `ToolError` objects instead of raising, and are audit-logged with masked project IDs.
- Do not invent GCP/ADK API facts or savings: record unknowns as VERIFY in `docs/ASSUMPTIONS.md`.
- Every customer permission lives in Terraform (`terraform/modules/customer_onboarding`).
- Python 3.12, checks: `ruff check .`, `ruff format --check .`, `mypy`, `pytest`; Terraform: `terraform fmt -check -recursive terraform`.
- Pin GitHub Actions to commit SHAs.
