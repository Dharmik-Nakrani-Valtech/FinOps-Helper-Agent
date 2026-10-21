This guide uses **one new GCP project** for both the platform (Cloud Run) and the data (billing export). Placeholders are in `<...>`. I haven't run this against a project, and the order comes from the Terraform and `docs/RUNBOOK.md`.

## Before you start

- **Tools:** you need `gcloud` and `terraform` (version 1.5 or later). Run `gcloud auth login` and `gcloud auth application-default login`.
- **Billing access:** you need a **billing account** you can link, and rights to enable billing export on it. If you can't view the billing account, ask your admin.
- **Project permissions:** you need Owner on the new project, or at least the project IAM admin, service account admin, service usage admin and BigQuery admin roles.

## Step 1: Create and prepare the project

```powershell
gcloud auth login
gcloud config set project <PROJECT_ID>
gcloud services enable serviceusage.googleapis.com cloudresourcemanager.googleapis.com
```

Terraform enables the other APIs itself.

## Step 2: Create the billing export dataset (manual)

1. Create the dataset, either with Terraform (set `create_billing_dataset = true`, plus optional `billing_export_location` and `billing_account_id` in `terraform.tfvars`, then `terraform apply -target='module.billing_export'`) or by hand: `bq --location=<LOCATION> mk --dataset <PROJECT_ID>:<BILLING_EXPORT_DATASET>`. The dataset ID must use only letters, digits and underscores.
2. Enabling the export itself is still manual (Terraform cannot do it). In Cloud Console, go to Billing, then Billing export, then **Standard usage cost**, then Edit settings. Pick the project and dataset, then Save.
3. Do this **now**, because the export isn't retroactive. The first tables can take hours to appear, and cost questions return nothing until they do.

## Step 3: Configure Terraform

In `terraform/envs/poc`, create `terraform.tfvars`. It is gitignored, so never commit it.

```hcl
customer_project_id       = "<PROJECT_ID>"
platform_project_id       = "<PROJECT_ID>"          # same project
platform_region           = "europe-west1"
platform_sa_email         = "finops-platform@<PROJECT_ID>.iam.gserviceaccount.com"
billing_export_dataset_id = "<BILLING_EXPORT_DATASET>"
deploy_platform           = true
recommender_locations     = "<ZONE>,<REGION>"       # where your VMs/disks/IPs live
invoker_members           = ["user:<you@valtech.com>"]   # who may open the private service
```

The `platform_sa_email` format assumes the default account ID `finops-platform`, as in the earlier answer. If your project has no VMs yet, leave `recommender_locations` empty for now.

## Step 4: First Terraform apply (partial)

Cloud Run can't start while its secrets have no value, so apply in two stages. Run this in `terraform/envs/poc`:

```powershell
terraform init
terraform apply `
  -target='module.platform[0].google_project_service.required' `
  -target='module.platform[0].google_service_account.platform' `
  -target='module.platform[0].google_artifact_registry_repository.images' `
  -target='module.platform[0].google_secret_manager_secret.django_secret_key' `
  -target='module.platform[0].google_secret_manager_secret.admin_password'
```

If an API call fails with a propagation error, wait a minute and retry.

## Step 5: Load the two secrets

The secret IDs are `finops-helper-django-secret-key` and `finops-helper-admin-password`. Check them with `gcloud secrets list`. Generate long random values and write each to a temp file with no trailing newline. Run `gcloud secrets versions add <id> --data-file=<file>` and delete the file. Don't paste either value anywhere.

## Step 6: Build the image

From the repo root:

```powershell
gcloud builds submit --tag europe-west1-docker.pkg.dev/<PROJECT_ID>/finops-helper/finops-helper:v1 .
```

A PERMISSION_DENIED right after enabling the API usually passes on retry.

## Step 7: Full apply

Add `platform_image = "europe-west1-docker.pkg.dev/<PROJECT_ID>/finops-helper/finops-helper:v1"` to `terraform.tfvars`, then run `terraform apply`. This creates Cloud Run and the customer read-only service account, and lets the platform account impersonate it. Note the `readonly_sa_email` and `service_url` outputs.

## Step 8: Open the app

```powershell
gcloud run services proxy finops-helper --region europe-west1 --project <PROJECT_ID>
```

The first use asks to install a component, so run it interactively. Browse http://localhost:8080 and sign in as `admin`. Read the password once with `gcloud secrets versions access latest --secret=finops-helper-admin-password`.

## Step 9: Connect and use

1. Enter your project ID, the `readonly_sa_email` and the billing table in **Connect and test**. The table is `<PROJECT_ID>.<DATASET>.gcp_billing_export_v1_<BILLING_ACCOUNT_ID with dashes as underscores>`, which you can see in BigQuery.
2. Click **Load recommendations** and ask the sample chat questions.
3. Add more users at `/admin/`. Users are lost on restart because the default database is ephemeral SQLite. For persistence you need Postgres, which this Terraform doesn't create.

## Check it's working

- **Overview tab:** cost tiles and charts appear once the billing export has data (it can take hours after you enable it).
- **Resources tab:** all resources in the project, counted by type (up to 500).
- **Metrics tab:** VM CPU, Cloud SQL CPU and bucket size appear only if the project has such resources and Monitoring has reported data for them.
- **Recommendations tab:** a new project has no idle resources, so an empty table is expected until you create some.
- There is no demo mode; every figure comes from the project you connect.

