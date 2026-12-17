output "platform_sa_email" {
  description = "Pass this as platform_sa_email to each customer_onboarding module."
  value       = google_service_account.platform.email
}

output "service_name" {
  description = "Cloud Run service name (used in the proxy command)."
  value       = google_cloud_run_v2_service.app.name
}

output "service_url" {
  description = "Cloud Run URL (still requires an authorized invoker)."
  value       = google_cloud_run_v2_service.app.uri
}

output "github_wif_provider" {
  description = "Set as the WIF_PROVIDER repository variable."
  value       = local.wif_enabled ? google_iam_workload_identity_pool_provider.github[0].name : null
}

output "github_deployer_sa_email" {
  description = "Set as the WIF_SERVICE_ACCOUNT repository variable."
  value       = local.wif_enabled ? google_service_account.deployer[0].email : null
}

output "cloud_build_service_account" {
  description = "The account that builds run as and that was granted the build roles (null when grant_cloud_build_roles is false)."
  value       = var.grant_cloud_build_roles ? local.cloud_build_sa_email : null
}

output "notify_webhook_secret" {
  description = "Secret that holds the chat webhook URL; add its value out-of-band (null when scheduled notifications are off)."
  value       = local.notify_enabled ? google_secret_manager_secret.notify_webhook[0].secret_id : null
}

output "notify_job" {
  description = "Cloud Run job that sends notifications (null when scheduled notifications are off). Run it once by hand with: gcloud run jobs execute <name> --region <region>."
  value       = local.notify_enabled ? google_cloud_run_v2_job.notify[0].name : null
}

output "db_password_secret" {
  description = "Secret that holds the shared database user's password (null when no database is configured). Written by Terraform when create_database is true; otherwise add its value out-of-band."
  value       = local.db_enabled ? google_secret_manager_secret.db_password[0].secret_id : null
}

output "database_connection_name" {
  description = "Cloud SQL connection name <project>:<region>:<instance> of the shared database (null when none)."
  value       = local.db_enabled ? local.db_connection_name : null
}
