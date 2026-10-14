## Summary
<!-- What and why, in 1-3 lines. -->

## Least-privilege checklist
- [ ] Cloud access stays **read-only**; no new write/admin roles (list any new role and why below)
- [ ] No static keys, JSON key files, tokens or passwords added (impersonation / WIF only)
- [ ] No real project, org or billing IDs; placeholders only (`<CUSTOMER_PROJECT_ID>`, ...)
- [ ] Any new BigQuery access is **dataset-level**, not project-wide
- [ ] LLM still never writes SQL: fixed templates, query parameters, partition filter, `maximum_bytes_billed`
- [ ] New/changed tools are typed (Pydantic), return error objects, and are audit-logged with masked project IDs
- [ ] Answers still cite data source and time range
- [ ] Unsure GCP/ADK API facts are recorded as VERIFY in `docs/ASSUMPTIONS.md`
- [ ] Terraform: `fmt`, `validate`, plan reviewed; no public IAM members (`allUsers`)
- [ ] Customer onboarding permission changes are in `terraform/modules/customer_onboarding`

## New IAM roles / scopes (if any)
<!-- role, scope (org/folder/project/dataset), justification -->

## Testing
- [ ] `ruff check .`, `mypy`, `pytest`
