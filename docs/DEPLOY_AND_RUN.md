# Deploy and run FinOps Helper

How to deploy the whole system into one GCP project, run it day to day, update it and remove it. After deploying, check each tab with the table in 4.3 and the troubleshooting table in section 10.

Placeholders are in `<...>`. Never put real project IDs or secrets in the repo, and never create service account key files.

## 1. What gets deployed

```
You (browser) -> gcloud run services proxy -> Cloud Run: Django + AI agent
                                               |  runs as the platform service account
                                               v  (impersonation, no keys)
                     read-only service account in the same project
                     |-- BigQuery billing export dataset  (cost)
                     |-- Cloud Asset Inventory            (all resources)
                     |-- Cloud Monitoring                 (metrics)
                     '-- Recommender API                  (recommendations)
                     Vertex AI (Gemini) answers the chat; dashboard tabs call no LLM
```

| Created by Terraform (`terraform/envs/single_project`)                         | Not created                                                     |
| -------------------------------------------------------------------------------- | --------------------------------------------------------------- |
| Required APIs, platform and read-only service accounts, impersonation permission | The GCP project and its billing link                            |
| Artifact Registry repo, Cloud Run service (private), two empty secrets           | Cloud Billing export (a Console switch)                         |
| Billing export BigQuery dataset                                                  | A database (users and sessions use SQLite and reset on restart) |
| Read-only roles: BigQuery, Asset, Monitoring, Recommender                        | Terraform remote state (state is local)                         |

## 2. Prerequisites

1. An existing GCP project with a billing account linked.
2. Your user is Owner on it (or has IAM admin, service account admin, service usage admin, Secret Manager admin, Cloud Run admin, Artifact Registry admin and BigQuery admin).
3. `gcloud` and `terraform` (1.5 or later) on PATH; Windows PowerShell 5.1 or PowerShell 7.
4. Sign in twice:
   ```powershell
   gcloud auth login
   gcloud auth application-default login
   ```
5. You can open Cloud Console > Billing > Billing export for the billing account (needed once, in step 3.3).

## 3. Deploy

### 3.1 Dry run (changes nothing)

```powershell
.\scripts\deploy.ps1 -ProjectId <PROJECT_ID> -PlanOnly
```

Pass: tools, login and project checks succeed, then a Terraform plan prints (about 34 resources to add). Read it.

### 3.2 Deploy

```powershell
.\scripts\deploy.ps1 -ProjectId <PROJECT_ID> `
  -BillingAccountId <BILLING_ACCOUNT_ID> `
  -RecommenderLocations "<ZONE>,<REGION>" `
  -InvokerMember "user:<you@example.com>"
```

| Option                                                               | Meaning                                                                                                                                                                                                                                                                                                |
| -------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `-BillingAccountId`                                                | Optional; only used to print the expected export table name                                                                                                                                                                                                                                            |
| `-RecommenderLocations`                                            | Zones/regions of your VMs, disks and IPs; leave out if none yet                                                                                                                                                                                                                                        |
| `-AllowPublicAccess`                                               | Open the Cloud Run URL to the internet so it works directly in a browser, protected by the app login. Off by default. Pass it on every deploy or the URL becomes private again                                                                                                                         |
| `-InvokerMember`                                                   | Who may open the app (repeatable); defaults to your gcloud account                                                                                                                                                                                                                                     |
| `-Region` / `-BillingExportDataset` / `-BillingExportLocation` | Defaults: `europe-west1`, `billing_export`, `EU`                                                                                                                                                                                                                                                 |
| `-UseExistingBillingDataset`                                       | The export dataset already exists (for example you created it by hand): do not create one, and name it exactly with `-BillingExportDataset`. If the name differs from the dataset the export really writes to, the read-only account gets access to the wrong dataset and Connect fails at "Dry-run" |
| `-Model` / `-VertexLocation`                                     | Gemini model ID for the chat and the Vertex AI location (default `global`). Use when the default model is not available to your project; find one with `scripts/check_model.ps1`                                                                                                                   |
| `-ImageTag` / `-SkipBuild`                                       | Pin the image tag / reuse an image that already exists                                                                                                                                                                                                                                                 |
| `-AutoApprove`                                                     | Skip Terraform's confirmation (otherwise answer `yes`)                                                                                                                                                                                                                                               |

What it does, in order (safe to re-run; finished work is skipped):

1. Checks tools, login, project and billing; enables two bootstrap APIs; `terraform init`.
2. Terraform stage 1: APIs, platform service account, Artifact Registry, two **empty** secrets.
3. Generates a random Django key and admin password and stores them in Secret Manager. They are never printed and never enter Terraform state. A secret that already has a value is left alone.
4. Builds the image with Cloud Build (up to 3 attempts).
5. Terraform stage 2: Cloud Run, read-only service account, impersonation, billing dataset.

It is two stages because Cloud Run cannot start while a secret it references has no value.

### 3.3 Enable billing export (manual, once)

Cloud Console > Billing > Billing export > **Standard usage cost** > Edit settings. Choose your project and the dataset (`billing_export` by default) and save. The export is not retroactive: history starts now and the first table can take hours to appear.

## 4. Run

### 4.1 Open the app

**Directly at the Cloud Run URL (no proxy).** Deploy with `-AllowPublicAccess` (section 3.2). The script prints the URL at the end (also `terraform output service_url` in `terraform/envs/single_project`), for example `https://finops-helper-<id>.<region>.run.app`. Open it in any browser and sign in. Always pass `-AllowPublicAccess` on later deploys: running without it makes the URL private again.

What protects a public URL: nobody can use anything without signing in; sign-in locks a username for 5 minutes after 5 wrong attempts (even for the right password); `/admin/` uses the same locked sign-in; passwords set in the admin need 12+ characters and cannot be common or all digits; roles limit what each user can do (4.4); cookies are secure and HTTPS-only. The bootstrap `admin` password is a 64-character random value. What it does not do: hide the login page from the internet, or stop slow guessing spread over many instances, so keep strong passwords. A locked username can be locked by someone else for a few minutes. An organisation policy that restricts public access ("domain restricted sharing") will make the deploy fail at the public IAM step; your project then needs an exception or the private mode below.

**Private mode, through the proxy** (the default without `-AllowPublicAccess`):

```powershell
gcloud run services proxy finops-helper --region <REGION> --project <PROJECT_ID>
```

Browse http://localhost:8080 (keep port 8080: the CSRF allow-list is for that port). The first use asks to install a component, so run it in an interactive terminal. Leave the window open while you use the app. Only accounts in `-InvokerMember` can use the proxy.

Sign in as `admin`. Read the generated password once and do not paste it anywhere:

```powershell
gcloud secrets versions access latest --secret=finops-helper-admin-password --project <PROJECT_ID>
```

### 4.2 Connect the project

If you deployed with `-BillingAccountId` (or `-BillingExportTable`), the app is **already connected** to its own project for every user: nothing to do, and it stays connected after sign-out, session expiry and restarts. The Connection tab then says so. Use the steps below only to connect a different project, or if you deployed without a billing account.

Open the **Connection** tab and enter:

- Project ID: `<PROJECT_ID>`
- Read-only service account: the email the script printed (`finops-helper-ro@<PROJECT_ID>.iam.gserviceaccount.com` by default)
- Billing export table: `<PROJECT_ID>.<DATASET>.gcp_billing_export_v1_<BILLING_ACCOUNT_ID with _ instead of ->`

Click **Connect and test**: it impersonates the account and dry-runs a query. A connection you make by hand lives in your browser session, so it lasts as long as the login (24 hours by default) and is lost on sign-out.

**Sessions:** a login lasts 24 hours, then you sign in again (change it with `DJANGO_SESSION_HOURS`, which the Terraform module does not expose yet). Restarts and scale-out no longer log you out: the admin user is recreated with a fixed password salt derived from the Django secret key, so every instance accepts the same login cookie. Rotating the Django secret key, or changing the admin secret, does sign everyone out.

### 4.3 Use it

| Tab             | Shows                                                                                         |
| --------------- | --------------------------------------------------------------------------------------------- |
| Overview        | Spend tiles, top cost drivers, change vs previous period (filters: period, group by, compare) |
| Recommendations | Idle VMs, disks, IPs and rightsizing with the API's own savings estimates                     |
| Resources       | Every resource in the project by type, plus a one-type search with labels                     |
| Metrics         | VM CPU, Cloud SQL CPU, bucket size (average and peak)                                         |
| Ask AI          | Natural-language questions answered only from tool results, with sources                      |

### 4.4 Manage users and roles

Staff users see an **Admin** tab in the app; it opens the admin panel at `/admin/`. There, **Users** is where you add people, deactivate them (untick **Active**) and give them a role. A new user has **no access** until a role is assigned: they sign in and see a "No access yet" notice.

| Role (group)            | Can do                                                                                                                                                                  |
| ----------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Viewer**        | The dashboard tabs: Overview, Recommendations, Resources, Metrics. No model calls, cannot change the project                                                            |
| **Analyst**       | Viewer plus the **Ask AI** chat (each question costs model calls)                                                                                                 |
| **Administrator** | Analyst plus connecting a different project and managing users. Adding someone to this role also sets their **Staff status**, which they need to open `/admin/` |

- **What is enforced:** the API checks the role on every request (a forbidden request makes no model or Google call), and the page only shows the tabs the role allows. Superusers (the bootstrap `admin`) can do everything.
- **Delegation is limited:** an Administrator can manage normal accounts only. They cannot see superusers, cannot set the superuser flag or individual permissions, can only assign the three roles above, and cannot delete their own account. Only a superuser can manage groups and permissions.
- **Edits to a role stick:** roles are created the first time the app starts and are never overwritten, so a superuser can change what a role allows in the admin (Groups) and a restart keeps that.
- The database resets on restart (SQLite), so users and role assignments you add are lost then; only the bootstrap `admin` is recreated. A persistent database is needed to keep them.

### 4.5 Logs

```powershell
gcloud run services logs read finops-helper --region <REGION> --project <PROJECT_ID> --limit 50
```

Audit lines (one per tool call, project IDs masked) are in Cloud Logging: `resource.type="cloud_run_revision" AND jsonPayload.tool:*`. They show tool, masked params, row count, bytes billed and latency.

### 4.6 Run it locally instead (development)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
$env:DJANGO_DEBUG = "1"; $env:FINOPS_RECOMMENDER_LOCATIONS = "<ZONE>,<REGION>"; $env:PYTHONPATH = "..\agent"
cd web
..\.venv\Scripts\python manage.py migrate
..\.venv\Scripts\python manage.py createsuperuser
..\.venv\Scripts\python manage.py runserver
```

Needs `gcloud auth application-default login` as a user who may impersonate the read-only service account (tokenCreator), and Gemini access for chat. There is no demo mode: connect a real project on the Connection tab. Checks: `.venv\Scripts\ruff check .`, `ruff format --check .`, `mypy`, `pytest`.

### 4.7 Create sample resources to see live data

A new project has little to show. `terraform/envs/test_resources` creates a few small labelled resources (VM, unattached disk and IP, bucket, Cloud Run, BigQuery dataset) with its own state, and removes them again with `terraform destroy`. It costs a little, and the Metrics tab only shows them from the next UTC day. See its README for the commands and timings.

## 5. Update to a new version

Pull the new code and re-run the same deploy command from 3.2. It builds a new image tag and stage 2 rolls Cloud Run to it; stage 1 changes nothing. No billing data or Terraform-managed resource is lost.

## 6. Rotate secrets or change a password

- Django key: add a new version (`gcloud secrets versions add finops-helper-django-secret-key --data-file=<file>` with a file you delete afterwards), then redeploy so a new Cloud Run revision reads it. All sessions are signed out.
- Admin password: change it in `/admin/` (Users > admin > Password). The secret only seeds the user when it is created, so rotating the secret alone does not change an existing user's password.

## 7. Add or remove other projects

This setup analyses only the project it is deployed into. To analyse another project, apply `terraform/modules/customer_onboarding` there (see `terraform/envs/poc` and its README) and connect it on the Connection tab with that project's read-only service account.

## 8. Remove everything

```powershell
terraform -chdir=terraform/envs/single_project destroy
```

The billing dataset is protected: Terraform will not delete it while it holds tables. Delete it in BigQuery yourself if you really want it gone, then run destroy again. Turn off the billing export in Cloud Console separately.

## 9. Cost

Cloud Run scales to zero. Costs come from Artifact Registry storage, BigQuery queries (capped per query at 5 GiB by default), Vertex AI calls for chat, and Secret Manager. Dashboard tabs call no LLM.

## 10. Troubleshooting

| Symptom                                                  | Likely cause and fix                                                                                                                                                                                                                                                                                                                                                                                                   |
| -------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Script stops at preflight                                | Missing tool, `gcloud auth application-default login` not done, or the project is not visible to you                                                                                                                                                                                                                                                                                                                 |
| Build fails 3 times                                      | New project: Cloud Build may need roles on its default build service account (VERIFY V27); also retry after a minute                                                                                                                                                                                                                                                                                                   |
| Cloud Run revision fails to start                        | A secret has no enabled version; re-run the script (step 3 fills it)                                                                                                                                                                                                                                                                                                                                                   |
| The direct URL answers 403 Forbidden (Google error page) | The deploy was made without `-AllowPublicAccess`, so the service is private; re-run with it (and with your usual options)                                                                                                                                                                                                                                                                                            |
| "Too many failed sign-in attempts"                       | A username was locked for 5 minutes after 5 wrong passwords; wait, then use the right password. The lock is cleared by a successful sign-in                                                                                                                                                                                                                                                                            |
| Browser says 403 at the proxy                            | Your account is not in `-InvokerMember`; re-run with it                                                                                                                                                                                                                                                                                                                                                              |
| Login works but actions return 403                       | CSRF: use http://localhost:8080 exactly (not another port)                                                                                                                                                                                                                                                                                                                                                             |
| Connect fails at "Impersonate"                           | Platform service account lacks tokenCreator on the read-only account; re-run stage 2                                                                                                                                                                                                                                                                                                                                   |
| Connect fails at "Dry-run"                               | Wrong table name, no export data yet, or `dataViewer` missing on the dataset. Run `bq show --format=prettyjson <PROJECT>:<DATASET>` and look for the read-only account (role READER) in `access`; if it is missing, the dataset name given to the deploy differs from the one the export writes to: re-run with `-BillingExportDataset <real name> -UseExistingBillingDataset` and your other original options |
| Overview empty                                           | The billing export has no data in that window yet                                                                                                                                                                                                                                                                                                                                                                      |
| Metrics or Resources empty                               | No such resources, or Monitoring/Asset Inventory has not reported yet                                                                                                                                                                                                                                                                                                                                                  |
| Chat says the AI model is not available (404 NOT_FOUND)  | The default Gemini model is retired or not enabled for this project or location. Run `.\scripts\check_model.ps1 -ProjectId <PROJECT_ID>` to list models that answer, then redeploy with `-Model <id>` (and `-VertexLocation <region>` if only a region works)                                                                                                                                                    |
| 429                                                      | Per-user rate limit (chat 20/min, onboard 5/min, recommendations 10/min, dashboard 60/min)                                                                                                                                                                                                                                                                                                                             |
| Logged out before 24 hours                               | The Django secret key or admin password secret changed, or the app was deployed before the fixed-salt bootstrap. Sign in once more                                                                                                                                                                                                                                                                                     |
| Extra users or a manual connection vanished              | Instance restarted (SQLite resets, only the admin is recreated) or the 24-hour session ended                                                                                                                                                                                                                                                                                                                           |

## 11. Known limits

- Not yet run end to end in a real project: see VERIFY V26 and V27, and the inventory/metrics items V23 to V25 in `docs/ASSUMPTIONS.md`.
- Tuning variables such as `FINOPS_MAX_BYTES_BILLED`, the rate limits and `FINOPS_MODEL` exist in the app but are not exposed by the Terraform module; changing them needs a module edit.
- Local Terraform state: keep `terraform/envs/single_project/terraform.tfstate`, or move it to a GCS backend.
