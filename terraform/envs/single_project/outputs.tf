output "service_url" {
  description = "Cloud Run URL. Open it directly when public_access is true; otherwise use proxy_command."
  value       = module.platform.service_url
}

output "platform_sa_email" {
  description = "Identity Cloud Run runs as; it impersonates the read-only SA."
  value       = module.platform.platform_sa_email
}

output "readonly_sa_email" {
  description = "Enter this in the app's Connection tab."
  value       = module.customer_onboarding.readonly_sa_email
}

output "billing_export_dataset" {
  description = "<project>:<dataset> the export must be pointed at."
  value       = module.customer_onboarding.billing_export_dataset
}

output "expected_billing_table" {
  description = "Expected export table for the Connection tab (null without billing_account_id)."
  value       = local.expected_billing_table
}

output "public_access" {
  description = "True when the URL is open to the internet (app login is the only gate)."
  value       = var.allow_public_access
}

output "proxy_command" {
  description = "Opens the private service on http://localhost:8080."
  value       = "gcloud run services proxy ${module.platform.service_name} --region ${var.region} --project ${var.project_id}"
}
