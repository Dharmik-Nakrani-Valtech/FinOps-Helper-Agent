terraform {
  required_version = ">= 1.5.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

provider "google" {
  project = var.customer_project_id
}

module "customer_onboarding" {
  source = "../../modules/customer_onboarding"

  project_id                = var.customer_project_id
  platform_sa_email         = var.platform_sa_email
  billing_export_project_id = var.billing_export_project_id
  billing_export_dataset_id = var.billing_export_dataset_id
}

output "readonly_sa_email" {
  value = module.customer_onboarding.readonly_sa_email
}
