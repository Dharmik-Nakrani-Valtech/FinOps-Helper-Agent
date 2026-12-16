variable "project_id" {
  description = "Customer project that hosts the read-only service account and runs BigQuery jobs."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a valid GCP project ID (6-30 chars, lowercase letters, digits, hyphens)."
  }
}

variable "platform_sa_email" {
  description = "Email of the FinOps Helper platform service account allowed to impersonate the read-only SA."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z][a-z0-9-]{4,28}[a-z0-9]\\.iam\\.gserviceaccount\\.com$", var.platform_sa_email))
    error_message = "platform_sa_email must be a service account email (<name>@<project>.iam.gserviceaccount.com)."
  }
}

variable "readonly_sa_account_id" {
  description = "account_id of the read-only service account created in the customer project."
  type        = string
  default     = "finops-helper-ro"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.readonly_sa_account_id))
    error_message = "readonly_sa_account_id must be 6-30 chars: lowercase letters, digits, hyphens."
  }
}

variable "billing_export_project_id" {
  description = "Project that holds the billing export dataset. Defaults to project_id when null."
  type        = string
  default     = null

  validation {
    condition     = var.billing_export_project_id == null || can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.billing_export_project_id))
    error_message = "billing_export_project_id must be null or a valid GCP project ID."
  }
}

variable "billing_export_dataset_id" {
  description = "BigQuery dataset receiving the standard usage cost export. Access is granted on this dataset only."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_]{1,1000}$", var.billing_export_dataset_id))
    error_message = "billing_export_dataset_id may contain only letters, digits and underscores."
  }
}

variable "enable_apis" {
  description = "Enable the required APIs in the customer project via google_project_service."
  type        = bool
  default     = true
}

variable "grant_service_usage_consumer" {
  description = "Grant serviceusage.serviceUsageConsumer so impersonated calls can use the customer project as quota project."
  type        = bool
  default     = true
}

variable "recommender_roles" {
  description = "Recommender viewer roles. VERIFY against current docs (see docs/ASSUMPTIONS.md)."
  type        = set(string)
  default     = ["roles/recommender.computeViewer"]

  validation {
    condition     = alltrue([for r in var.recommender_roles : can(regex("^roles/recommender\\.([A-Za-z]*Viewer|viewer)$", r))])
    error_message = "Only read-only recommender viewers are allowed: roles/recommender.<name>Viewer or roles/recommender.viewer."
  }
}
