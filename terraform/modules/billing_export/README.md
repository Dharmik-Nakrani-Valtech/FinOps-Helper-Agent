# billing_export

Creates the BigQuery dataset that receives the Cloud Billing **Standard usage cost** export, and enables the BigQuery API. Run it before `customer_onboarding`, which grants the read-only SA `bigquery.dataViewer` on this dataset.

## Manual step Terraform does not do
Cloud Console > Billing > Billing export > Standard usage cost > Edit settings: pick the project and dataset from this module and save. The export is not retroactive; it only covers time after you enable it, and the first table can take hours to appear. (VERIFY: no Terraform resource for this was found.)

## Usage

```hcl
module "billing_export" {
  source             = "../../modules/billing_export"
  project_id         = "<PROJECT_ID>"
  dataset_id         = "<BILLING_EXPORT_DATASET>"
  location           = "EU"
  billing_account_id = "<BILLING_ACCOUNT_ID>" # optional, only for the expected_billing_table output
}
```

The dataset is never deleted with a non-empty state unless `delete_contents_on_destroy = true`.
