output "project_id" {
  description = "Project holding the dataset."
  value       = google_bigquery_dataset.billing_export.project
}

output "dataset_id" {
  description = "Pass to the customer_onboarding module as billing_export_dataset_id."
  value       = google_bigquery_dataset.billing_export.dataset_id
}

output "location" {
  description = "Dataset location."
  value       = google_bigquery_dataset.billing_export.location
}

output "expected_billing_table" {
  description = "Expected standard-export table (<project>.<dataset>.gcp_billing_export_v1_<account>), or null without billing_account_id. The table appears only after the export is enabled and data lands."
  value = var.billing_account_id == null ? null : join(".", [
    var.project_id,
    var.dataset_id,
    "gcp_billing_export_v1_${replace(var.billing_account_id, "-", "_")}",
  ])
}
