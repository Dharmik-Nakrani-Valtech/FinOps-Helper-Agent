# Verify the app in your own GCP project

Do the steps in order; each one says what a pass looks like and what to do if it fails. Placeholders are in `<...>`; never paste real secrets or key files anywhere. Names assume the Terraform defaults: Cloud Run service `finops-helper`, platform SA `finops-platform`, read-only SA `finops-helper-ro`.

## 0. What you need first
- The platform is deployed (`docs/RUN.md` steps 1-8) and you can open it through `gcloud run services proxy`.
- The customer module is applied, so the read-only SA exists. Get its email: `terraform output readonly_sa_email` in `terraform/envs/poc`.
- Billing export is enabled to your dataset. It is not retroactive, and the first table can take hours to appear.

## 1. Check the infrastructure (before opening the app)
Run these in PowerShell with your project ID.

| Check | Command | Pass |
|---|---|---|
| APIs enabled | `gcloud services list --enabled --project <PROJECT_ID>` | Lists bigquery, cloudasset, recommender, monitoring, iamcredentials, aiplatform, run, secretmanager |
| Cloud Run is up | `gcloud run services describe finops-helper --region <REGION> --project <PROJECT_ID> --format="value(status.conditions[0].status)"` | `True` |
| Secrets have values | `gcloud secrets versions list finops-helper-django-secret-key --project <PROJECT_ID>` (and `finops-helper-admin-password`) | An `enabled` version in each |
| Impersonation works | `gcloud auth print-access-token --impersonate-service-account=<READONLY_SA_EMAIL>` | Prints a token (do not paste it anywhere). Needs tokenCreator for your own user, so it can fail even when the app is fine |
| Billing table exists | `bq ls <PROJECT_ID>:<BILLING_EXPORT_DATASET>` | A table named `gcp_billing_export_v1_...` |

If the billing table is missing, stop: enable the export (Console, Billing, Billing export, Standard usage cost) and come back later.

## 2. Open the app and sign in
1. `gcloud run services proxy finops-helper --region <REGION> --project <PROJECT_ID>` and browse http://localhost:8080.
2. Sign in as `admin`. Read the password once: `gcloud secrets versions access latest --secret=finops-helper-admin-password --project <PROJECT_ID>`.
3. **Pass:** the page opens on the **Connection** tab, badge "not connected".

## 3. Connect the project (Connection tab)
Enter the project ID, the read-only SA email and the billing table `<PROJECT_ID>.<DATASET>.gcp_billing_export_v1_<ACCOUNT_ID with _>`, then **Connect and test**.
- **Pass:** both steps tick, the badge turns "connected", and the app jumps to Overview.
- **Fail at "Impersonate":** the platform SA lacks tokenCreator on the read-only SA, or the IAM Credentials API is off. Re-apply `terraform/envs/poc` and check `platform_sa_email` matches the real account.
- **Fail at "Dry-run":** wrong table name, the export has no table yet, or the read-only SA lacks `bigquery.dataViewer` on the dataset.

## 4. Check each tab

| Tab | What to do | Pass | Empty or error means |
|---|---|---|---|
| **Overview** | Open it; change Period and Group by | KPI tiles, "Top cost drivers" bars, "Change vs previous period" bars, each with a Table view | No rows: the export has no data in that window yet. "Byte cap exceeded": pick a shorter period |
| **Recommendations** | Click **Load recommendations** | A table, or "No recommendations returned" | Empty is normal for a new project. `NOT_CONFIGURED`: `FINOPS_RECOMMENDER_LOCATIONS` is empty (set `recommender_locations` in Terraform). `PERMISSION_DENIED`: Recommender API off or role missing (VERIFY V10) |
| **Resources** | Open it | A count badge, bars by asset type, and a table of everything in the project | Empty: wait a few minutes (Asset Inventory is eventually consistent) or confirm the Cloud Asset API is enabled |
| **Metrics** | Pick VM CPU, Cloud SQL CPU and Bucket size | One bar per resource with average and peak | "No data": the project has no such resources, or Monitoring has not reported yet (VMs need to be running) |
| **Ask AI** | Click a suggested question | An answer ending with a Source (data source and time range) | "The agent failed to answer": check Vertex AI access and the model (VERIFY V15/V16) |

To get something to see: a small running VM gives CPU metrics and a Resources row; a Storage bucket gives bucket size. Recommendations for idle resources can take days to appear (how long is unverified).

## 5. Cross-check the numbers against Google's own consoles
Do this once so you trust the dashboard.
- **Cost:** BigQuery console, run a query on your export table summing `cost` grouped by `service.description` for the same dates. Net cost in the app is `cost + credits`, so include `credits`. Compare with the Overview bars.
- **Resources:** `gcloud asset search-all-resources --scope=projects/<PROJECT_ID> --limit=20` should list the same resources as the Resources tab.
- **Metrics:** Cloud Console, Monitoring, Metrics Explorer, metric `compute.googleapis.com/instance/cpu/utilization`, same 7 days. The app's average is the mean of daily means and the peak is the highest daily maximum, so small differences from a different alignment are expected.
- **Recommendations:** Console, Recommendation Hub, should match the Recommendations tab's items and savings.

## 6. Check the audit log
In Cloud Logging for the project, query: `resource.type="cloud_run_revision" AND jsonPayload.tool:*`
- **Pass:** one entry per tool call with `tool`, masked `params` (project IDs like `de***01`), `status`, `row_count`, `bytes_billed`, `latency_ms`.
- Billing queries should show small `bytes_billed` values (a pruned query can be 0; BigQuery bills a 10 MB minimum otherwise).

## 7. Check access is read-only and private
- Open the Cloud Run URL directly in a browser without the proxy: it should be refused (the service is never public).
- IAM: the read-only SA should hold only the roles in `terraform/modules/customer_onboarding/README.md`. No service account keys should exist: `gcloud iam service-accounts keys list --iam-account=<READONLY_SA_EMAIL>` shows only the `SYSTEM_MANAGED` key.

## Troubleshooting quick reference

| Symptom | Likely cause |
|---|---|
| 409 "Onboard a customer project first" | You have not connected yet, or the session cookie expired; reconnect on the Connection tab |
| 429 Too many requests | Per-user rate limit (chat 20/min, onboard 5/min, recommendations 10/min, dashboard 60/min) |
| `PERMISSION_DENIED` | A role or API is missing on the customer project; compare IAM with the module README |
| `BIGQUERY_ERROR` | Wrong table, no export data yet, or the byte cap was exceeded |
| `BACKEND_UNAVAILABLE` | Impersonation failed at call time; recheck tokenCreator |
| Users or sessions vanish | The default database is ephemeral SQLite and resets on restart; use Postgres for persistence |

## What is still unverified
The inventory and metrics tools, the GKE/Run/Functions asset types and the recommendation savings sign have never run against a real project (see `docs/ASSUMPTIONS.md`: V11, V14b, V23, V24, V25). If a result looks wrong, note which tab, what you expected and any error code, and record it there.
