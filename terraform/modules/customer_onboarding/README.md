# customer_onboarding

Creates a **read-only** service account in a customer project, lets the FinOps Helper platform SA impersonate it (no keys), and grants least-privilege read access.

## What it grants

| Scope | Role | Why |
|---|---|---|
| Billing export **dataset** | `roles/bigquery.dataViewer` | Read export tables (not project-wide) |
| Customer project | `roles/bigquery.jobUser` | Run query jobs |
| Customer project | `roles/cloudasset.viewer` | Asset Inventory lookups |
| Customer project | `roles/recommender.computeViewer` (configurable) | Idle VM/disk/IP, rightsizing (VERIFY) |
| Customer project | `roles/monitoring.viewer` | Metrics context |
| Customer project | `roles/serviceusage.serviceUsageConsumer` (toggle) | Quota project for impersonated calls |
| Org/folders (off by default) | cloudasset/recommender/monitoring viewers | Multi-project coverage |
| Read-only SA | `roles/iam.serviceAccountTokenCreator` -> platform SA | Impersonation |

## Usage

```hcl
module "customer_onboarding" {
  source                    = "../../modules/customer_onboarding"
  project_id                = "<CUSTOMER_PROJECT_ID>"
  platform_sa_email         = "<PLATFORM_SA_EMAIL>"
  billing_export_dataset_id = "<BILLING_EXPORT_DATASET>"
}
```

## Customer onboarding checklist (one page)

1. [ ] **Billing export (manual, not retroactive):** (the dataset can be created with `modules/billing_export`; enabling the export itself cannot) Cloud Console > Billing > Billing export > enable *Standard usage cost* export to a BigQuery dataset. Data is only exported from the moment it is enabled, so enable it first.
2. [ ] Note the export project and dataset ID (`<BILLING_EXPORT_DATASET>`); wait for the first tables to appear (can take hours).
3. [ ] Obtain `<PLATFORM_SA_EMAIL>` from the FinOps Helper operator.
4. [ ] Ensure the applier has: project IAM admin, service account admin, service usage admin, and BigQuery dataset admin on the export dataset.
5. [ ] Copy `envs/poc/terraform.tfvars.example` to `terraform.tfvars`, fill in the placeholders (never commit it).
6. [ ] `terraform init && terraform plan` and review the IAM bindings with the customer's security owner.
7. [ ] `terraform apply`; send the `readonly_sa_email` output to the operator.
8. [ ] Operator runs `POST /api/onboard` (impersonation + dry-run query connectivity check).
9. [ ] Optional: org/folder bindings (`enable_org_bindings = true`) need org-level IAM rights and explicit customer approval.
10. [ ] Offboarding: `terraform destroy` removes the SA and all bindings.

## Notes

- No service account keys are created, ever.
- If the export dataset is in a different project, the applier needs dataset IAM rights there.
- Org/folder bindings are additive and default off.
