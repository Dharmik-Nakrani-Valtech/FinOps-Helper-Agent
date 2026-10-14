# Runbook

## Deploy the platform (once)
1. In `terraform/envs/poc`, set variables (copy `terraform.tfvars.example`; never commit it). Apply with `deploy_platform = true`, plus `enable_github_wif = true` and `github_repository = "<OWNER>/<REPO>"` for CI publishing.
2. Add the Django secret key value out-of-band: generate a long random value and run `gcloud secrets versions add <django_secret_key_secret_id> --data-file=-` (never paste it into Terraform or the repo).
3. In GitHub, set repository **variables** `WIF_PROVIDER`, `WIF_SERVICE_ACCOUNT`, `AR_REPOSITORY` from the Terraform outputs. No secrets are needed.
4. Merge to `main`; the `Publish image` workflow pushes the image. Re-apply Terraform with `image = <pushed image>` and the `allowed_hosts` / `csrf_trusted_origins` for the Cloud Run URL.
5. Grant access with `invoker_members` (never public).

## Onboard a customer
Follow `terraform/modules/customer_onboarding/README.md` (billing export first), apply, then call `POST /api/onboard` with the project ID, read-only SA email and export table.

## Troubleshooting
| Symptom | Likely cause |
|---|---|
| `onboard` step `impersonation` | Platform SA lacks tokenCreator on the customer SA, or IAM Credentials API disabled |
| `onboard` step `dry_run_query` | Wrong table, export not yet populated, or no dataset-level dataViewer |
| `BIGQUERY_ERROR` in chat | Byte cap exceeded (shorten the range) or missing permissions |
| `PERMISSION_DENIED` from recommender | Role missing or API disabled; see VERIFY V10 |
| `NOT_CONFIGURED` | Set `FINOPS_RECOMMENDER_LOCATIONS` |
| 429 | Per-user rate limit (20 chat/min, 5 onboard/min) |

## Logs
Audit lines are JSON on the `finops.audit` logger (stdout on Cloud Run): tool, masked params, row_count, bytes_billed, latency_ms.

## Offboard
`terraform destroy` for the customer module removes the SA and all bindings.

## Rotate / revoke
No long-lived credentials exist. To cut access immediately, remove the tokenCreator binding or disable the customer read-only SA.
