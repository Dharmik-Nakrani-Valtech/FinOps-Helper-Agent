# Deploy and run FinOps Helper

The complete guide: deploy the whole system into one GCP project, check it, run it day to day, update it and remove it.

Placeholders are in `<...>`. Never put real project IDs or secrets in the repo, and never create service account key files.

> **Bash instead of PowerShell (macOS, Linux, WSL, Cloud Shell):** use `scripts/deploy.sh` for every `deploy.ps1` command in this guide. Options are the same in kebab-case: `-ProjectId X` is `--project-id X`, `-PlanOnly` is `--plan-only`, `-AllowPublicAccess` is `--allow-public-access`, `-InvokerMember` is `--invoker-member` (repeat it for several), `-RecommenderRoles` is `--recommender-role` (repeat it). `scripts/deploy.sh --help` lists them all. It needs `gcloud`, `terraform`, `curl` and `openssl`. For the day-to-day commands below use `scripts/run.sh`: `local` (4.6), `check`, `proxy --project-id <PROJECT_ID>` (private mode, section 4.2), `logs --project-id <PROJECT_ID>` and `notify`. The helper scripts this guide mentions (`check_model`, `find_recommender_roles`, `check_recommenders`) are PowerShell and are not in `scripts/` of this checkout; there is no bash version.

## 0. The short version

1. Sign in with an account that **owns the project** (section 2).
2. Make sure `terraform/envs/single_project` has **no** `terraform.tfvars` (section 3.1).
3. Decide your billing export case and access mode with the table in 3.2.
4. Dry run: `.\scripts\deploy.ps1 -ProjectId <PROJECT_ID> <options> -PlanOnly`
5. Deploy: the same command without `-PlanOnly`.
6. If the billing export is not switched on yet, switch it on in Cloud Console (3.4).
7. Open the printed URL, sign in as `admin` (4.1) and check each tab (4.3).

## 1. What gets deployed

```
Browser --> Cloud Run URL (public + app login)      or      gcloud run services proxy (private)
                |
                v
     Cloud Run: Django + AI agent, running as the platform service account
                |  impersonation, no keys
                v
     read-only service account in the same project
        |-- BigQuery billing export dataset   (cost)
        |-- Cloud Asset Inventory             (all resources)
        |-- Cloud Monitoring                  (metrics)
        '-- Recommender API                   (recommendations)
     Vertex AI (Gemini) answers the chat; the dashboard tabs call no model
```

| Created by Terraform (`terraform/envs/single_project`)                           | Not created                                                     |
| -------------------------------------------------------------------------------- | --------------------------------------------------------------- |
| Required APIs, platform and read-only service accounts, impersonation permission | The GCP project and its billing link                            |
| Artifact Registry repo, Cloud Run service, two secrets (values added by script)  | Cloud Billing export itself (a Console switch)                  |
| Billing export BigQuery dataset (unless you point at an existing one)            | A database (users and sessions use SQLite and reset on restart) |
| Read-only roles: BigQuery, Asset, Monitoring, Recommender                        | Terraform remote state (state is local)                         |

## 2. Prerequisites

1. An existing GCP project with a billing account linked.
2. An account that can manage it: **Owner** is simplest. Narrower roles work only if they cover service usage, IAM and service accounts, Secret Manager, Cloud Run, Artifact Registry, BigQuery and Cloud Build.
3. `gcloud` and `terraform` (1.11 or later, for the write-only database password) on PATH; Windows PowerShell 5.1 or PowerShell 7.
4. Sign in twice, **as the account from step 2**:
   ```powershell
   gcloud auth login
   gcloud auth application-default login
   ```
   Terraform uses the second login (application default credentials), which can be a different account from the first. The script prints both, warns if they differ, and checks that the Terraform identity holds the permissions it needs before changing anything.
5. For the billing export (3.4): a billing role on the billing account that pays for the project (for example Billing Account Administrator or Costs Manager). If a different person holds it, they do that one step.

## 3. Deploy

### 3.1 Before the first run

- **No variable file.** Terraform applies `terraform.tfvars` / `*.auto.tfvars` over the options this script passes, so old values (project, dataset, model, even the container image) would silently win. The script refuses to run while one exists in `terraform/envs/single_project`. Rename it: `Rename-Item terraform\envs\single_project\terraform.tfvars terraform.tfvars.disabled`.
- **One Terraform state per project.** The script selects a workspace named after the project, so deploying to project B never touches what was created for project A (see 11 for moving an older deployment in).
- **A model your project can call** (the default may be unavailable to new projects):
  ```powershell
  .\scripts\check_model.ps1 -ProjectId <PROJECT_ID>
  ```
  It tests Gemini models with a tiny prompt and prints a working ID; pass it as `-Model <id>` (and `-VertexLocation <region>` if only a region works).

### 3.2 Choose your options

| Question                                                  | Options to add                                                                                                                       |
| --------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| Billing export not set up yet                             | Nothing: an empty dataset `billing_export` is created; you then switch the export on (3.4). Add `-BillingAccountId <ID>` so the app is pre-connected |
| Export dataset already exists **in this project**         | `-UseExistingBillingDataset -BillingExportDataset <dataset>`                                                                         |
| Export dataset is in **another project** (central billing)| `-BillingExportProject <project> -BillingExportDataset <dataset>` (your account needs rights to grant read access on that dataset)    |
| Export type                                               | Standard is assumed. For the Detailed export add `-DetailedExport`, or pass the exact table: `-BillingExportTable <project>.<dataset>.<table>` (the full name) |
| Who opens the app                                         | Private (default): `-InvokerMember "user:<you@example.com>"` and use the proxy. Public URL protected by the app login: `-AllowPublicAccess` |
| Recommendations                                           | Nothing: zones and regions are discovered from your VMs, disks and addresses. Or `-RecommenderLocations europe-west1-b,europe-west1-c` (no spaces) |

All options:

| Option                                                  | Meaning                                                                                                                              |
| ------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `-ProjectId`                                            | Required. The project to deploy into                                                                                                 |
| `-BillingAccountId`                                     | Billing account ID; derives the expected export table name so the app can pre-connect                                                |
| `-BillingExportTable`                                   | Exact full table `<project>.<dataset>.<table>` (wins over the derived name)                                                          |
| `-DetailedExport`                                       | The export is the Detailed usage cost export (`gcp_billing_export_resource_v1_<ACCOUNT>`, one row per resource)                      |
| `-UseExistingBillingDataset`                            | Do not create the dataset; it must already exist with exactly `-BillingExportDataset`                                                |
| `-BillingExportProject`                                 | The dataset lives in another project; it is only read, never created                                                                 |
| `-BillingExportDataset` / `-BillingExportLocation`      | Dataset name and location for a new dataset. Defaults: `billing_export`, `EU`                                                        |
| `-AllowPublicAccess`                                    | Open the Cloud Run URL to the internet (4.1). Off by default. Pass it on **every** deploy or the URL becomes private again           |
| `-InvokerMember`                                        | Who may open the private service (repeatable); defaults to your gcloud account                                                       |
| `-MaxBytesBilledGiB`                                   | Per-query BigQuery byte cap in GiB (1 to 1024; default 5). Raise it if cost queries fail with `BYTE_CAP_EXCEEDED`, which a large Detailed export can cause. Queries are billed by bytes scanned |
| `-PartitionMode`                                        | `ingestion` (default: the billing table is partitioned by load time) or `usage_start_time` (partitioned by that column). Needed if cost queries fail with `PARTITION_MODE_MISMATCH` |
| `-RecommenderRoles`                                     | Extra read-only recommender viewer roles for the read-only account (comma-separated). Allowed: `roles/recommender.<name>Viewer` (for example `roles/recommender.cloudsqlViewer`) and the generic `roles/recommender.viewer`, which covers every recommender and is the simplest; admin, editor and service roles such as `roles/run.viewer` are rejected. `roles/recommender.computeViewer` is always kept. Needed for the recommenders the tab lists as "Needs permission" |
| `-Parallelism`                                          | Concurrent Google API calls in Terraform (default: Terraform's 10). Lower it, for example `3`, on a slow or flaky network |
| `-Model` / `-VertexLocation`                            | Gemini model ID and Vertex AI location (default `global`)                                                                            |
| `-RecommenderLocations`                                 | Optional comma-separated zones; junk that is not a GCP zone or region is rejected                                                    |
| `-Region`                                               | Cloud Run and registry region. Default `europe-west1`                                                                                |
| `-ImageTag` / `-SkipBuild`                              | Pin the image tag / reuse an image that already exists                                                                               |
| `-PlanOnly` / `-AutoApprove`                            | Dry run, no changes / skip Terraform's confirmation prompts                                                                          |

### 3.3 Run it

Dry run first (changes nothing except enabling two bootstrap APIs and creating the project's state workspace):

```powershell
.\scripts\deploy.ps1 -ProjectId <PROJECT_ID> -PlanOnly <your options>
```

Pass: the identity and permission lines look right, then a Terraform plan prints (about 34 resources to add on a fresh project; fewer if you reuse an existing dataset). Read it, then run the same command without `-PlanOnly`. Example for an export dataset that exists in the same project, public URL:

```powershell
.\scripts\deploy.ps1 -ProjectId <PROJECT_ID> -AllowPublicAccess `
  -UseExistingBillingDataset -BillingExportDataset <DATASET> `
  -BillingExportTable <PROJECT_ID>.<DATASET>.<EXPORT_TABLE> `
  -Model <WORKING_MODEL_ID>
```

What the script does, in order (safe to re-run; finished work is skipped):

1. **Preflight:** tools, no variable file, location format, the gcloud account and the Terraform identity with its permissions on the project, project visible, billing enabled (warning only), and that an "existing" billing dataset really exists (it lists the datasets it can see if not). Then it enables two bootstrap APIs, runs `terraform init` and selects the project's workspace.
2. **Terraform stage 1:** APIs, platform service account, Artifact Registry, two **empty** secrets.
3. **Secrets:** generates a random Django key and admin password into Secret Manager. They are never printed and never enter Terraform state; a secret that already has a value is left alone.
4. **Image:** builds the container with Cloud Build (up to 3 attempts).
5. **Terraform stage 2:** Cloud Run, read-only service account, impersonation, billing dataset access (and the dataset if it is created here).

It is two stages because Cloud Run cannot start while a secret it references has no value. At the end it prints the URL (or the proxy command), the admin password command and the values for the Connection tab.

### 3.4 Switch on billing export (manual, once)

Skip this if the export already writes to your dataset. Otherwise: Cloud Console > Billing > Billing export > **Standard usage cost** (or **Detailed usage cost**) > Edit settings. Choose the project and dataset and save. The export is not retroactive: history starts now and the first table can take hours to appear.

## 4. Run

### 4.1 Open the app

**Directly at the Cloud Run URL (no proxy)** when deployed with `-AllowPublicAccess`. The script prints the URL (also `terraform output service_url` in `terraform/envs/single_project`), for example `https://finops-helper-<id>.<region>.run.app`. Open it in any browser and sign in.

What protects a public URL: nobody can use anything without signing in; sign-in locks a username for 5 minutes after 5 wrong attempts (even for the right password); `/admin/` uses the same locked sign-in; passwords set in the admin need 12+ characters and cannot be common or all digits; roles limit what each user can do (4.4); cookies are secure and HTTPS-only. The bootstrap `admin` password is a 64-character random value. What it does not do: hide the login page from the internet, or stop slow guessing spread over many instances, so keep strong passwords. A locked username can be locked by someone else for a few minutes. For a client's project, confirm that public access is approved; an organisation policy that restricts it ("domain restricted sharing") makes the deploy fail at the public IAM step, and then the private mode below is the way.

**Private mode, through the proxy** (the default without `-AllowPublicAccess`):

```powershell
gcloud run services proxy finops-helper --region <REGION> --project <PROJECT_ID>
```

Browse http://localhost:8080 (keep port 8080: the CSRF allow-list is for that port). The first use asks to install a component, so run it in an interactive terminal and leave the window open. Only accounts in `-InvokerMember` can use the proxy.

Sign in as `admin`. Read the generated password once and do not paste it anywhere:

```powershell
gcloud secrets versions access latest --secret=finops-helper-admin-password --project <PROJECT_ID>
```

### 4.2 Connect the project

If you deployed with `-BillingAccountId` or `-BillingExportTable`, the app is **already connected** to its own project for every user: nothing to do, and it stays connected after sign-out, session expiry and restarts. Use the Connection tab only to connect a different project, or if you deployed without either option. Enter:

- Project ID: `<PROJECT_ID>`
- Read-only service account: the email the script printed (`finops-helper-ro@<PROJECT_ID>.iam.gserviceaccount.com` by default)
- Billing export table: the **full** name `<PROJECT>.<DATASET>.<TABLE>` (Standard: `gcp_billing_export_v1_<ACCOUNT_ID with _ instead of ->`; Detailed: `gcp_billing_export_resource_v1_<...>`)

Click **Connect and test**: it impersonates the account and dry-runs a query. A connection made by hand lives in your browser session, so it lasts as long as the login and is lost on sign-out.

**Sessions:** a login lasts 24 hours, then you sign in again (`DJANGO_SESSION_HOURS` changes it; the Terraform module does not expose it yet). Restarts and scale-out do not log you out: the admin user is recreated with a fixed password salt derived from the Django secret key, so every instance accepts the same login cookie. Rotating the Django secret key or the admin secret signs everyone out.

### 4.3 Use it, and check it works

| Tab             | Shows                                                                                         | If it is empty                                                                 |
| --------------- | --------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| Overview        | Spend tiles, top cost drivers, change vs previous period (filters: period, group by, compare) | The export has no data in that window yet (it can take hours after enabling it) |
| Recommendations | **All** active recommendations from every supported Google Recommender that applies to the project (Compute idle VM, disk, IP and rightsizing, Cloud SQL, Cloud Run, GKE, BigQuery, Cloud Storage, images, committed use), sorted by saving, with priority and a list of what was checked | Each recommender that did not apply, or that the read-only account may not read, is listed under "What was checked". Nothing to analyse for a recommender is normal; a missing permission is named exactly |
| Resources       | Every resource by type (click a bar or pick a type), search, 25 per page, labels, plus a one-type search | Wait a few minutes (Asset Inventory is eventually consistent)                   |
| Metrics         | VM CPU, Cloud SQL CPU, bucket size (average and peak)                                         | No such resources, or none has a complete UTC day of data yet                   |
| Ask AI          | Natural-language questions answered only from tool results, with sources                      | A model error message names the fix (see 10)                                    |

To cross-check numbers: compare cost with a BigQuery query on the export table (net cost = cost + credits), resources with `gcloud asset search-all-resources --scope=projects/<PROJECT_ID> --limit=20`, and CPU with Metrics Explorer (`compute.googleapis.com/instance/cpu/utilization`).

### 4.4 Manage users and roles

Staff users see an **Admin** tab in the app; it opens the admin panel at `/admin/`. There, **Users** is where you add people, deactivate them (untick **Active**) and give them a role. A new user has **no access** until a role is assigned: they sign in and see a "No access yet" notice.

| Role (group)      | Can do                                                                                                                                                         |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Viewer**        | The dashboard tabs: Overview, Recommendations, Resources, Metrics. No model calls, cannot change the project                                                   |
| **Analyst**       | Viewer plus the **Ask AI** chat (each question costs model calls)                                                                                              |
| **Administrator** | Analyst plus connecting a different project and managing users. Adding someone to this role also sets their **Staff status**, which they need to open `/admin/` |

- **What is enforced:** the API checks the role on every request (a forbidden request makes no model or Google call), and the page only shows the tabs the role allows. Superusers (the bootstrap `admin`) can do everything.
- **Delegation is limited:** an Administrator can manage normal accounts only. They cannot see superusers, cannot set the superuser flag or individual permissions, can only assign the three roles above, and cannot delete their own account. Only a superuser can manage groups and permissions.
- **The connection is shared:** when an Administrator connects a project successfully, it is saved for everyone, so Viewers and Analysts (who cannot connect) see the same project without doing anything. Order used for each user: their own connection, else the one an Administrator saved, else the deployment default (`FINOPS_DEFAULT_*`). Until one of these exists, Viewers see "No project is connected. Ask an administrator to connect one".
- **Edits to a role stick:** roles are created the first time the app starts and never overwritten, so a superuser can change what a role allows (Groups) and a restart keeps it.
- The database resets on restart (SQLite): users and role assignments you add are lost then; only the bootstrap `admin` is recreated. Keeping them needs a persistent database.

### 4.5 Logs

```powershell
gcloud run services logs read finops-helper --region <REGION> --project <PROJECT_ID> --limit 50
```

Audit lines (one per tool call, project IDs masked) are in Cloud Logging: `resource.type="cloud_run_revision" AND jsonPayload.tool:*`. They show tool, masked params, row count, bytes billed and latency.

### 4.6 Run it locally instead (development)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
$env:DJANGO_DEBUG = "1"; $env:PYTHONPATH = "..\agent"
cd web
..\.venv\Scripts\python manage.py migrate
..\.venv\Scripts\python manage.py createsuperuser
..\.venv\Scripts\python manage.py runserver
```

Needs `gcloud auth application-default login` as a user who may impersonate the read-only service account (tokenCreator), and Gemini access for chat. There is no demo mode: connect a real project on the Connection tab. A local `.env` is only for docker compose and the ADK dev UI; `FINOPS_RECOMMENDER_LOCATIONS` there must be real zones or left out. Checks: `.venv\Scripts\ruff check .`, `ruff format --check .`, `mypy`, `pytest`.

### 4.7 Create sample resources to see live data

A new project has little to show. `terraform/envs/test_resources` creates a few small labelled resources (VM, unattached disk and IP, bucket, Cloud Run, BigQuery dataset) with its own state, and removes them again with `terraform destroy`. It costs a little, and the Metrics tab only shows them from the next UTC day. See its README.

**Recommendations show everything that answers.** The tab asks 13 recommenders (4 Compute and 9 others, see `CANDIDATES` in `agent/finops_agent/tools/recommender.py`) in parallel at the locations where your project has resources, shows only ACTIVE items (not dismissed, claimed or finished ones), and never fails because one recommender does not apply. Savings are Google's own 30-day projections; security or reliability advice has none. To include a recommender the read-only account may not read yet, the tab names the missing permission: run `.\scripts\find_recommender_roles.ps1 -ProjectId <PROJECT_ID> -Permission <name>[,<name>]` to get the narrowest read-only viewer role that contains it, then redeploy with `-RecommenderRoles roles/recommender.<name>Viewer` (or grant it at once with the `gcloud projects add-iam-policy-binding` command the script prints). Some permissions exist only in the generic `roles/recommender.viewer` (read-only recommendations for the whole project; Cloud Run and Cloud Storage soft delete are examples), so for "show me everything" that single role is the practical grant; narrower per-product viewers exist for others (for example `roles/recommender.bigqueryPartitionClusterViewer`). The tab also lists what the project contains, to help you choose (several allowed; `computeViewer` is always kept). `.\scripts\check_recommenders.ps1 -ProjectId <PROJECT_ID>` shows from your own account which recommenders answer and where. Adding a recommender to the app is one line in `CANDIDATES`.

## 5. Update to a new version

Pull the new code and re-run the **same** deploy command from 3.3 (including `-AllowPublicAccess`, `-Model` and the billing options: the inputs exist only for that run, so omitting one resets it to its default). It builds a new image tag and stage 2 rolls Cloud Run to it. No billing data or Terraform-managed resource is lost.

### 5.1 Scheduled notifications (optional)

Off by default. It sends new findings and budget alerts to a chat webhook on a schedule, through a Cloud Run job started by Cloud Scheduler (all in Terraform). It needs three things first:
1. **A shared database** (see 5.2). Without it the job would forget what it already announced and would not see budgets or accepted risks, so Terraform refuses to create the job.
2. **A webhook** (Slack-style incoming webhook; Teams is untested) and its domain.
3. Security review from the Valtech security owner before enabling it for a customer (ASSUMPTIONS N1).

Set these Terraform inputs (environment variables work with the deploy scripts, which pass the other inputs the same way; a `terraform.tfvars` in the env folder takes priority over them), then run the same deploy command as in 3.3:

```bash
export TF_VAR_create_database="true"            # or use an existing instance, see 5.2
export TF_VAR_notify_schedule="0 8 * * 1"        # Mondays 08:00 in notify_time_zone
export TF_VAR_notify_time_zone="Europe/London"
export TF_VAR_notify_allowed_hosts="hooks.slack.com"
export TF_VAR_app_url="https://<YOUR_SERVICE_URL>" # optional, linked in the message
```

After the apply, add the webhook URL (read from stdin, nothing is printed or stored in Terraform state), then redeploy or wait for the next revision:

```bash
printf '%s' "<WEBHOOK_URL>"  | gcloud secrets versions add finops-helper-notify-webhook  --data-file=- --project <PROJECT_ID>
```

Try it once by hand before relying on the schedule: `gcloud run jobs execute finops-helper-notify --region <REGION> --project <PROJECT_ID> --wait`, then read the execution's log in Cloud Logging (Cloud Run job `finops-helper-notify`). Remove the schedule by clearing `notify_schedule` and applying again. A failed run is not retried; see ASSUMPTIONS N8 to N12 for what is still unverified.

### 5.2 Shared PostgreSQL database (optional, needed for 5.1)

By default the app keeps its data (finding decisions, budgets, rule settings, check history, notification state) in a SQLite file inside the container, which is lost on restart and not shared between instances. Switch on a real database with one of:

- **Create one here:** `export TF_VAR_create_database="true"`, then run the same deploy command as in 3.3. Terraform creates a Cloud SQL for PostgreSQL instance (`<service>-db`), a database and user (`finops`), daily backups with point-in-time recovery (7 days), and a generated 32-character password. The password goes straight into the `<service>-db-password` secret and the database as a write-only value: it never appears in the plan, the state or any output. The instance has a public IPv4 address with no authorized networks and TLS required, so it can only be reached through Cloud SQL's connector (which Cloud Run uses); no VPC is created. Defaults: `db-f1-micro` (cheapest, shared-core, no availability SLA, fine for a pilot), `POSTGRES_16`, one zone, 10 GB disk that grows. Change them with `database_tier` (use `db-custom-<vCPU>-<MiB>` for production), `database_version`, `database_availability` (`REGIONAL` adds a standby), `database_disk_gb`.
- **Use one you already have:** leave `create_database` unset and set `export TF_VAR_database='{instance_connection_name="<PROJECT>:<REGION>:<INSTANCE>",name="finops",user="finops"}'`. The database and user must already exist; add the user's password with `printf '%s' "<DB_PASSWORD>" | gcloud secrets versions add finops-helper-db-password --data-file=- --project <PROJECT_ID>`.

The web service creates the tables when it starts (`migrate`), so deploy the service before the first scheduled run. Cost: the instance bills while it exists, even when idle; check Google's current Cloud SQL pricing for your tier and region before enabling. Rotate the generated password by raising `database_password_version` (2, 3, ...) and applying, then restart the web service and re-run the job. A new instance name cannot be reused for about a week after deletion.

## 6. Rotate secrets or change a password

- Django key: add a new version (`gcloud secrets versions add finops-helper-django-secret-key --data-file=<file>` with a file you delete afterwards), then redeploy so a new revision reads it. All sessions are signed out.
- Admin password: change it in `/admin/` (Users > admin > Password). The secret only seeds the user when it is created, so rotating the secret alone does not change an existing user's password.

## 7. Add or remove other projects

This setup analyses only the project it is deployed into. To analyse another project, apply `terraform/modules/customer_onboarding` there (see `terraform/envs/poc` and its README) and connect it on the Connection tab with that project's read-only service account and the billing export of the account that pays for it. The export holds costs only for projects linked to its billing account.

## 8. Remove everything

```powershell
terraform -chdir=terraform/envs/single_project workspace select <PROJECT_ID>
terraform -chdir=terraform/envs/single_project destroy
```

If you created the database (5.2) it is protected against deletion and holds the app's data: set `TF_VAR_database_deletion_protection="false"`, apply once, then destroy. Back it up first if you need the data.

Destroy needs the same variables the deploy used (project, region and so on); the quickest way is to set them as `TF_VAR_...` environment variables, or ask for a destroy option to be added to the script. The billing dataset is protected: Terraform will not delete it while it holds tables. Delete it in BigQuery yourself if you really want it gone, then run destroy again. Turn off the billing export in Cloud Console separately.

## 9. Cost

Cloud Run scales to zero. Costs come from Artifact Registry storage, BigQuery queries (capped per query at 5 GiB by default; the Detailed export is larger), Vertex AI calls for chat (a question costs at least two model calls), and Secret Manager. Dashboard tabs call no model.

## 10. Troubleshooting

| Symptom | Likely cause and fix |
| ------- | -------------------- |
| The script stops saying `terraform.tfvars` (or `*.auto.tfvars`) would override your options | Terraform applies variable files over the options the script passes, so old values (project, dataset, model, the placeholder container image) would silently win and e.g. leave Cloud Run on Google's "hello" container. Rename the file (`Rename-Item terraform.tfvars terraform.tfvars.disabled`) and use the script options |
| The script stops saying the Terraform identity is missing permissions, or Terraform fails with 403 "The caller does not have permission" on every project service | The account Terraform uses (application default credentials, shown as "Terraform identity (ADC)") is not allowed to manage the project, often because it differs from the project owner. Run `gcloud auth application-default login` as the owner, or have an owner grant that identity `roles/owner`, then re-run |
| `terraform plan` refreshes resources named after ANOTHER project (`[id=<old-project>/...]`) | Old state from another project was being reused. Use the current script (separate workspace per project). Do not apply a plan that replaces or destroys another project's resources |
| The script stops saying the billing export dataset does not exist, or Terraform fails with 404 "Not found: Dataset <project>:billing_export" | You told the deploy not to create the dataset (`-UseExistingBillingDataset` or `-BillingExportProject`) but no dataset with that name exists there. List datasets (`bq ls --project_id <PROJECT_ID>`) and re-run with the real name (`-BillingExportDataset`, plus `-BillingExportProject` if elsewhere), or drop the flag so an empty one is created. A partly finished deploy resumes safely |
| `billing_export_table must be the FULL name` | Give `<project>.<dataset>.<table>`, not only the table name |
| `-RecommenderLocations ... is not a list of GCP zones or regions` | Use comma-separated zones without spaces, or leave it out |
| Build fails with `403 ... does not have storage.objects.get access` (or cannot push the image or write logs) | The account Cloud Build runs as had no roles. Stage 1 now grants it, on the project's default Compute Engine account, read access to the uploaded source, write access to the image repository and log writing (Terraform `grant_cloud_build_roles`). Re-run the deploy; allow a minute or two for IAM to apply. If it still fails, run `gcloud builds get-default-service-account --project <PROJECT_ID>`; when it shows another account, re-run with `-CloudBuildServiceAccount <email>` (bash: `--cloud-build-service-account`). To manage these roles yourself use `-SkipCloudBuildRoles` (`--skip-cloud-build-roles`) |
| Build fails 3 times for another reason | Retry after a minute; read the first build error above the retry warning |
| Cloud Run revision fails to start | A secret has no enabled version; re-run the script (step 3 fills it) |
| The direct URL answers 403 Forbidden (a Google error page) | Deployed without `-AllowPublicAccess`, so the service is private; re-run with it and your usual options |
| Browser says 403 at the proxy | Your account is not in `-InvokerMember`; re-run with it |
| The page is Google's "hello" demo, not the app | The deploy ran with the placeholder image (often a leftover `terraform.tfvars`); fix that and re-run |
| "Too many failed sign-in attempts" | A username was locked for 5 minutes after 5 wrong passwords; wait, then use the right password |
| Login works but actions return 403 | In the proxy: use http://localhost:8080 exactly. Otherwise the role lacks the permission (4.4) |
| Connect fails at "Impersonate" | Platform service account lacks tokenCreator on the read-only account; re-run stage 2 |
| Connect fails at "Dry-run" | Wrong table name, no export data yet, or `dataViewer` missing on the dataset. Run `bq show --format=prettyjson <PROJECT>:<DATASET>` and look for the read-only account (role READER) in `access`; if missing, the dataset name given to the deploy differs from the one the export writes to: re-run with the real `-BillingExportDataset` (and `-UseExistingBillingDataset` or `-BillingExportProject`) |
| Cost answers or the Overview fail with a BigQuery error | The message now says which: `BIGQUERY_NOT_FOUND` (table or dataset name wrong, or the export has not created the table), `BIGQUERY_FORBIDDEN` (the read-only account needs `bigquery.dataViewer` on the export dataset and `bigquery.jobUser` on the project), `BYTE_CAP_EXCEEDED` (shorter date range, or deploy with `-MaxBytesBilledGiB <n>`), `PARTITION_MODE_MISMATCH` (deploy with `-PartitionMode usage_start_time`). Each includes the first line of Google's reason. The full audited error is in Cloud Logging: `gcloud logging read "resource.type=cloud_run_revision AND jsonPayload.status=error" --project <PROJECT_ID> --limit 5 --format="value(jsonPayload.tool,jsonPayload.error)"` |
| The Recommendations tab lists recommenders as "Needs permission" | The read-only account lacks that recommender's viewer role. The message names the exact permission (for example `recommender.cloudsqlInstanceIdleRecommendations.list`); run `.\scripts\find_recommender_roles.ps1 -ProjectId <PROJECT_ID> -Permission <that permission>`; it prints the role, the `-RecommenderRoles` value and a `gcloud` grant command. Needs Owner or Project IAM Admin to grant |
| Terraform fails with `context deadline exceeded` (often on `cloudresourcemanager.googleapis.com`) | A network timeout between your machine and Google, not a configuration problem. The script now warns up front when a Google API answers slowly or not at all, retries plan and auto-approved runs up to 3 times, and the provider waits up to 300 s per request. Just re-run; if it repeats, use `-Parallelism 3` and check VPN, proxy (`HTTPS_PROXY`) and firewall: `Test-NetConnection cloudresourcemanager.googleapis.com -Port 443` |
| Overview empty | The billing export has no data in that window yet |
| Metrics or Resources empty | No such resources, or Monitoring/Asset Inventory has not reported yet |
| Chat says the AI model is not available (404 NOT_FOUND) | The default Gemini model is retired or not enabled for this project or location. Run `.\scripts\check_model.ps1 -ProjectId <PROJECT_ID>`, then redeploy with `-Model <id>` (and `-VertexLocation <region>` if only a region works) |
| Chat says the model is rate limited (429) | Quota or burst limit on the model. Wait a minute, ask less often, request more quota in IAM & Admin > Quotas, or try another model |
| 429 on a tab | Per-user rate limit (chat 20/min, onboard 5/min, recommendations 10/min, dashboard 60/min) |
| Logged out before 24 hours | The Django secret key or admin password secret changed, or the app was deployed before the fixed-salt bootstrap. Sign in once more |
| Extra users or a manual connection vanished | Instance restarted (SQLite resets, only the admin is recreated) or the 24-hour session ended |

## 11. Known limits

- Not yet run end to end in a real project: see the VERIFY items in `docs/ASSUMPTIONS.md` (V23 to V37 in particular).
- The rate limits and the session length exist in the app but are not exposed by the Terraform module; changing them needs a module edit. The model and its location (`-Model`, `-VertexLocation`), the per-query byte cap (`-MaxBytesBilledGiB`) and the partition mode (`-PartitionMode`) are exposed.
- **Terraform state is kept per project** in a local workspace named after the project (`terraform/envs/single_project/terraform.tfstate.d/<project>/`, gitignored). Keep it, or move to a GCS backend.
- **Moving an older deployment into its project workspace.** If you deployed before per-project state and want to keep managing that project, copy its state in once (from the repo root; replace the ID), then check with `-PlanOnly` that nothing unexpected changes:
  ```powershell
  terraform -chdir=terraform/envs/single_project workspace new -state=terraform.tfstate <PROJECT_ID>
  terraform -chdir=terraform/envs/single_project workspace select default
  ```
  Keep the default workspace's copy as a backup; the script never uses it.
- The Detailed billing export is supported by the same queries but is larger and has not been tested against a real one.
