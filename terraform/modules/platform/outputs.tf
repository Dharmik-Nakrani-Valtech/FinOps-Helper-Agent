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

output "artifact_registry_repository" {
  description = "Docker repository path for image pushes."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "django_secret_key_secret_id" {
  description = "Secret to populate out-of-band: gcloud secrets versions add <id> --data-file=-"
  value       = google_secret_manager_secret.django_secret_key.secret_id
}

output "github_wif_provider" {
  description = "Set as the WIF_PROVIDER repository variable."
  value       = local.wif_enabled ? google_iam_workload_identity_pool_provider.github[0].name : null
}

output "github_deployer_sa_email" {
  description = "Set as the WIF_SERVICE_ACCOUNT repository variable."
  value       = local.wif_enabled ? google_service_account.deployer[0].email : null
}
