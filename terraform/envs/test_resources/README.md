# test_resources

Creates a few small, labelled demo resources so every FinOps Helper tab has real data to show. It has its own Terraform state and is separate from the real setup: `terraform destroy` here removes only these resources.

Cost is small but **not zero**: a VM, two 10 GB standard disks, a reserved external IP that is attached to nothing (billed while reserved), a bucket and a Cloud Run service that scales to zero. Check current prices in the Google Cloud pricing calculator, and destroy the resources when you are done.

## What it creates (all optional, all labelled `purpose=finops-helper-test`, `env=demo`, `team=finops`)

| Resource | Variable | Shows up in |
|---|---|---|
| VM `finops-demo-vm` (e2-micro, no external IP, own tiny network, service account with no roles, light on/off CPU loop) | `create_vm`, `generate_cpu_load` | Resources, Metrics (VM CPU), billing |
| Disk `finops-demo-idle-disk`, attached to nothing | `create_idle_disk` | Resources, idle-disk recommendation candidate |
| External IP `finops-demo-idle-ip`, attached to nothing | `create_idle_ip` | Resources, idle-IP recommendation candidate |
| Bucket `<PROJECT_ID>-finops-demo` with 3 small objects (private, public access blocked) | `create_bucket` | Resources, Metrics (bucket size, a few KiB) |
| Cloud Run `finops-demo-hello` (Google's hello image, internal-only, scales to zero) | `create_cloud_run` | Resources |
| BigQuery dataset `finops_demo` (empty) | `create_bigquery_dataset` | Resources |

Nothing here is reachable from the internet: the VM has no external IP, the bucket blocks public access and Cloud Run is internal-only. Cloud SQL and GKE are left out on purpose because they cost much more.

## Use it
Needs `gcloud auth application-default login` as a user who can create these resources in the project (Owner is enough).

```powershell
cd terraform/envs/test_resources
terraform init
terraform plan  -var="project_id=<PROJECT_ID>"
terraform apply -var="project_id=<PROJECT_ID>"
```

Options: `-var="region=..." -var="zone=..."` (default `europe-west1` / `europe-west1-b`), and `-var="create_idle_ip=false"` and similar to skip a resource. Set `generate_cpu_load=false` to leave the VM idle.

Then set the app's recommender locations to the output `recommender_locations` (for example `europe-west1-b,europe-west1`): in `terraform/envs/single_project` pass it as `recommender_locations` (or `-RecommenderLocations` to `scripts/deploy.ps1`) and apply, otherwise the Recommendations tab does not look there.

## When each tab shows data
These timings are what to expect, not guarantees; several have not been verified against a real project.

| Tab | Typical wait |
|---|---|
| Resources | A few minutes (Asset Inventory is eventually consistent). Try the label filter `env` = `demo` |
| Metrics | **Not until the next UTC day.** The Metrics tab only uses complete UTC days ending at the start of today, so resources created today have no complete day yet |
| Overview (cost) | Billing export lags by hours, and costs from small resources are small |
| Recommendations | Idle-resource recommendations need Google to observe the resource first; this can take days (exact time unverified), and the CPU-loaded VM is not expected to be flagged idle |

## Remove
```powershell
terraform destroy -var="project_id=<PROJECT_ID>"
```
Everything is removed, including the bucket's objects and the demo dataset. The APIs it enabled stay enabled (so other things in the project keep working).

## Notes
- State is local in this folder (gitignored); keep it until you destroy, or the resources must be deleted by hand.
- The bucket name is `<PROJECT_ID>-finops-demo`; if that name is taken globally, change `name` in `main.tf`.
- Not yet applied to a real project: validated with `terraform validate` and mocked plans only.
