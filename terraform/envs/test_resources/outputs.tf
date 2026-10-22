output "created" {
  description = "What was created, so you know what to look for in the dashboard."
  value = {
    vm            = var.create_vm ? "finops-demo-vm (${var.zone}, e2-micro)" : null
    idle_disk     = var.create_idle_disk ? "finops-demo-idle-disk" : null
    idle_ip       = var.create_idle_ip ? "finops-demo-idle-ip" : null
    bucket        = var.create_bucket ? "${var.project_id}-finops-demo" : null
    cloud_run     = var.create_cloud_run ? "finops-demo-hello" : null
    bigquery      = var.create_bigquery_dataset ? "finops_demo" : null
    common_labels = local.labels
  }
}

output "recommender_locations" {
  description = "Value for the platform's recommender_locations (FINOPS_RECOMMENDER_LOCATIONS) so the Recommendations tab queries where these resources live."
  value       = "${var.zone},${var.region}"
}
