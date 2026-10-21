# Creates the BigQuery dataset that the Cloud Billing "Standard usage cost" export writes into.
# Terraform cannot turn the export on (VERIFY: no google provider resource for it); enable it in
# Cloud Console > Billing > Billing export after applying. The export is not retroactive.

resource "google_project_service" "bigquery" {
  count = var.enable_apis ? 1 : 0

  project            = var.project_id
  service            = "bigquery.googleapis.com"
  disable_on_destroy = false
}

resource "google_bigquery_dataset" "billing_export" {
  project                    = var.project_id
  dataset_id                 = var.dataset_id
  location                   = var.location
  friendly_name              = "Cloud Billing export"
  description                = "Cloud Billing standard usage cost export, read by FinOps Helper."
  delete_contents_on_destroy = var.delete_contents_on_destroy

  depends_on = [google_project_service.bigquery]
}
