variable "customer_project_id" {
  description = "Sandbox customer project ID."
  type        = string
}

variable "platform_sa_email" {
  description = "Platform service account email (output platform_sa_email of the platform module)."
  type        = string
}

variable "billing_export_project_id" {
  description = "Project holding the billing export dataset (null = customer project)."
  type        = string
  default     = null
}

variable "billing_export_dataset_id" {
  description = "Billing export dataset ID."
  type        = string
}

variable "deploy_platform" {
  description = "Also deploy the platform module (Cloud Run, Artifact Registry, platform SA)."
  type        = bool
  default     = false
}

variable "platform_project_id" {
  description = "Platform project ID (used when deploy_platform = true)."
  type        = string
  default     = "placeholder-platform-0001"
}

variable "platform_region" {
  description = "Platform region."
  type        = string
  default     = "europe-west1"
}

variable "invoker_members" {
  description = "Principals allowed to invoke Cloud Run (never public)."
  type        = set(string)
  default     = []
}

variable "enable_github_wif" {
  description = "Create WIF resources for GitHub Actions image publishing."
  type        = bool
  default     = false
}

variable "github_repository" {
  description = "GitHub <owner>/<repo> allowed to publish images."
  type        = string
  default     = null
}

variable "recommender_locations" {
  description = "Comma-separated zones/regions to query for recommendations."
  type        = string
  default     = ""
}

variable "platform_image" {
  description = "Container image for Cloud Run (leave the default for the first apply, then set the pushed image)."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "create_billing_dataset" {
  description = "Create the billing export dataset with Terraform (the export itself is still enabled in Cloud Console)."
  type        = bool
  default     = false
}

variable "billing_export_location" {
  description = "Location of the billing export dataset (used when create_billing_dataset = true)."
  type        = string
  default     = "EU"
}

variable "billing_account_id" {
  description = "Optional billing account ID, only used to print the expected export table name."
  type        = string
  default     = null
}
