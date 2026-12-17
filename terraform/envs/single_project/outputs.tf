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

output "notify_webhook_secret" {
  description = "Secret to add the chat webhook URL to (null when scheduled notifications are off)."
  value       = module.platform.notify_webhook_secret
}

output "notify_job" {
  description = "Cloud Run job that sends notifications (null when off)."
  value       = module.platform.notify_job
}

output "db_password_secret" {
  description = "Secret to add the shared database user's password to (null when no database is configured)."
  value       = module.platform.db_password_secret
}

output "database_connection_name" {
  description = "Cloud SQL connection name of the shared database (null when none)."
  value       = module.platform.database_connection_name
}
