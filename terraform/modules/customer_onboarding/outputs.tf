output "readonly_sa_email" {
  description = "Email of the read-only SA. Provide this to the platform (POST /api/onboard)."
  value       = google_service_account.readonly.email
}

output "billing_export_dataset" {
  description = "Dataset the SA can read, as <project>:<dataset>. Treat as customer-confidential."
  value       = "${local.export_project_id}:${var.billing_export_dataset_id}"
}
