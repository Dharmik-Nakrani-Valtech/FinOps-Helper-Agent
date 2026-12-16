locals {
  export_project_id = coalesce(var.billing_export_project_id, var.project_id)

  required_apis = [
    "bigquery.googleapis.com",
    "cloudasset.googleapis.com",
    "recommender.googleapis.com",
    "monitoring.googleapis.com",
    "iamcredentials.googleapis.com",
    "serviceusage.googleapis.com",
  ]

  # Project-level read-only roles. bigquery.dataViewer is intentionally NOT here: it is dataset-scoped.
  project_roles = toset(concat(
    [
      "roles/bigquery.jobUser",
      "roles/cloudasset.viewer",
      "roles/monitoring.viewer",
    ],
    var.grant_service_usage_consumer ? ["roles/serviceusage.serviceUsageConsumer"] : [],
    tolist(var.recommender_roles),
  ))

  sa_member = "serviceAccount:${google_service_account.readonly.email}"
}

resource "google_project_service" "required" {
  for_each = var.enable_apis ? toset(local.required_apis) : toset([])

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_service_account" "readonly" {
  project      = var.project_id
  account_id   = var.readonly_sa_account_id
  display_name = "FinOps Helper read-only"
  description  = "Read-only identity impersonated by the FinOps Helper platform. No keys are created."
}

# Platform SA may impersonate (mint short-lived tokens for) the read-only SA. No keys.
resource "google_service_account_iam_member" "platform_token_creator" {
  service_account_id = google_service_account.readonly.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:${var.platform_sa_email}"
}

resource "google_project_iam_member" "readonly" {
  for_each = local.project_roles

  project = var.project_id
  role    = each.value
  member  = local.sa_member

  depends_on = [google_project_service.required]
}

# Dataset-level (not project-wide) read access to the billing export.
resource "google_bigquery_dataset_iam_member" "billing_export_viewer" {
  project    = local.export_project_id
  dataset_id = var.billing_export_dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = local.sa_member

  depends_on = [google_project_service.required]
}
