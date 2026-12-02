terraform {
  required_version = ">= 1.5.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
  }
}

provider "google" {
  project = var.customer_project_id
}

provider "google" {
  alias   = "platform"
  project = var.platform_project_id
  region  = var.platform_region
}

# Platform: Cloud Run + platform SA. Skip with deploy_platform = false when only onboarding a customer.
module "platform" {
  count     = var.deploy_platform ? 1 : 0
  source    = "../../modules/platform"
  providers = { google = google.platform }

  project_id      = var.platform_project_id
  region          = var.platform_region
  invoker_members = var.invoker_members

  recommender_locations = var.recommender_locations
  image                 = var.platform_image

  enable_github_wif = var.enable_github_wif
  github_repository = var.github_repository
}

# Optional: create the billing export dataset. The export itself is still enabled by hand (see the module README).
module "billing_export" {
  count  = var.create_billing_dataset ? 1 : 0
  source = "../../modules/billing_export"

  project_id         = coalesce(var.billing_export_project_id, var.customer_project_id)
  dataset_id         = var.billing_export_dataset_id
  location           = var.billing_export_location
  billing_account_id = var.billing_account_id
}

module "customer_onboarding" {
  source = "../../modules/customer_onboarding"

  project_id                = var.customer_project_id
  platform_sa_email         = var.platform_sa_email
  billing_export_project_id = var.billing_export_project_id
  billing_export_dataset_id = var.billing_export_dataset_id

  depends_on = [module.billing_export]
}

output "readonly_sa_email" {
  value = module.customer_onboarding.readonly_sa_email
}

output "expected_billing_table" {
  value = var.create_billing_dataset ? module.billing_export[0].expected_billing_table : null
}

output "service_url" {
  value = var.deploy_platform ? module.platform[0].service_url : null
}

output "github_wif_provider" {
  value = var.deploy_platform ? module.platform[0].github_wif_provider : null
}

output "github_deployer_sa_email" {
  value = var.deploy_platform ? module.platform[0].github_deployer_sa_email : null
}
