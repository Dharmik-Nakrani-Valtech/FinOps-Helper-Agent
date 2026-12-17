# Everything FinOps Helper needs in ONE GCP project: billing export dataset, the Cloud Run platform and the
# read-only customer identity. The platform SA email is wired automatically, so there is nothing to predict or copy.
# Use scripts/deploy.ps1 (it runs the two stages this config needs); see docs/DEPLOY_AND_RUN.md.
terraform {
  required_version = ">= 1.11.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
  # Slow networks (VPN, proxy, corporate firewall) can exceed the 120 s default per HTTP request.
  request_timeout = "300s"
}

locals {
  # Create the export dataset here unless it already exists. An export project that IS this project still counts
  # as "here"; another project means the dataset already lives there and is only read.
  create_dataset = var.create_billing_dataset && (var.billing_export_project_id == null || var.billing_export_project_id == var.project_id)
  export_project = coalesce(var.billing_export_project_id, var.project_id)

  # Same naming Google uses for each export kind; only a hint, the table exists once the export has data.
  export_table_prefix = var.billing_export_kind == "detailed" ? "gcp_billing_export_resource_v1_" : "gcp_billing_export_v1_"

  expected_billing_table = var.billing_account_id == null ? null : join(".", [
    local.export_project,
    var.billing_export_dataset_id,
    "${local.export_table_prefix}${replace(var.billing_account_id, "-", "_")}",
  ])

  # Read-only SA email is deterministic, so the platform can be pre-connected to it without a module cycle.
  readonly_sa_email = "${var.readonly_sa_account_id}@${var.project_id}.iam.gserviceaccount.com"

  default_billing_table = (
    var.billing_export_table != null ? var.billing_export_table : local.expected_billing_table != null ? local.expected_billing_table : ""
  )
}

module "billing_export" {
  count  = local.create_dataset ? 1 : 0
  source = "../../modules/billing_export"

  project_id         = var.project_id
  dataset_id         = var.billing_export_dataset_id
  location           = var.billing_export_location
  billing_account_id = var.billing_account_id
}

module "platform" {
  source = "../../modules/platform"

  project_id                = var.project_id
  region                    = var.region
  invoker_members           = var.invoker_members
  allow_public_access       = var.allow_public_access
  recommender_locations     = var.recommender_locations
  image                     = var.platform_image
  django_superuser_username = var.django_superuser_username
  model                     = var.model
  max_bytes_billed          = var.max_bytes_billed_gib == null ? 0 : floor(var.max_bytes_billed_gib * 1073741824)
  partition_mode            = var.partition_mode
  vertex_ai_location        = var.vertex_ai_location
  grant_cloud_build_roles   = var.grant_cloud_build_roles

  database                     = var.database
  create_database              = var.create_database
  database_tier                = var.database_tier
  database_version             = var.database_version
  database_availability        = var.database_availability
  database_disk_gb             = var.database_disk_gb
  database_deletion_protection = var.database_deletion_protection
  database_password_version    = var.database_password_version
  notify_schedule              = var.notify_schedule
  notify_time_zone             = var.notify_time_zone
  notify_allowed_hosts         = var.notify_allowed_hosts
  notify_min_severity          = var.notify_min_severity
  notify_include_titles        = var.notify_include_titles
  app_url                      = var.app_url

  cloud_build_service_account_email = var.cloud_build_service_account_email

  # Pre-connect the app to this project so the connection survives sign-in, expiry and restarts.
  default_connection = {
    project_id    = var.project_id
    sa_email      = local.readonly_sa_email
    billing_table = local.default_billing_table
  }
}

module "customer_onboarding" {
  source = "../../modules/customer_onboarding"

  project_id                = var.project_id
  readonly_sa_account_id    = var.readonly_sa_account_id
  platform_sa_email         = module.platform.platform_sa_email
  billing_export_project_id = var.billing_export_project_id
  billing_export_dataset_id = var.billing_export_dataset_id
  recommender_roles         = var.recommender_roles

  depends_on = [module.billing_export]
}
