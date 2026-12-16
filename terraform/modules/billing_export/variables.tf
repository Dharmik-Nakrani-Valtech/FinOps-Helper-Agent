variable "project_id" {
  description = "Project that will hold the billing export dataset."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a valid GCP project ID (6-30 chars, lowercase letters, digits, hyphens)."
  }
}

variable "dataset_id" {
  description = "BigQuery dataset ID for the billing export."
  type        = string
  default     = "billing_export"

  validation {
    condition     = length(var.dataset_id) <= 1024 && can(regex("^[A-Za-z0-9_]+$", var.dataset_id))
    error_message = "dataset_id may contain only letters, digits and underscores."
  }
}

variable "location" {
  description = "BigQuery dataset location (for example EU, US or europe-west1). Cannot be changed later."
  type        = string
  default     = "EU"
}

variable "billing_account_id" {
  description = "Optional billing account ID (XXXXXX-XXXXXX-XXXXXX). Only used to compute the expected export table name output."
  type        = string
  default     = null

  validation {
    condition     = var.billing_account_id == null || can(regex("^[A-Z0-9]{6}-[A-Z0-9]{6}-[A-Z0-9]{6}$", var.billing_account_id))
    error_message = "billing_account_id must look like XXXXXX-XXXXXX-XXXXXX."
  }
}

variable "enable_apis" {
  description = "Enable the BigQuery API on the project."
  type        = bool
  default     = true
}

variable "delete_contents_on_destroy" {
  description = "Allow terraform destroy to delete a non-empty dataset. Keep false: billing history is not retroactive."
  type        = bool
  default     = false
}
