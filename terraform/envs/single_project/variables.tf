variable "project_id" {
  description = "The one GCP project that hosts the platform, the billing export dataset and the read-only identity."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a valid GCP project ID (6-30 chars, lowercase letters, digits, hyphens)."
  }
}

variable "region" {
  description = "Region for Cloud Run and Artifact Registry."
  type        = string
  default     = "europe-west1"
}

variable "billing_export_dataset_id" {
  description = "BigQuery dataset ID of the billing export (letters, digits, underscores). Created here unless billing_export_project_id is set."
  type        = string
  default     = "billing_export"
}

variable "billing_export_location" {
  description = "Location of the billing export dataset (for example EU or US); cannot be changed later."
  type        = string
  default     = "EU"
}

variable "create_billing_dataset" {
  description = "Create the billing export dataset here. Set false if the dataset already exists (for example you created it by hand), then billing_export_dataset_id must name it exactly."
  type        = bool
  default     = true
}

variable "billing_export_project_id" {
  description = "Set only if the existing billing export dataset is in ANOTHER project (it is then not created here)."
  type        = string
  default     = null
}

variable "billing_account_id" {
  description = "Optional billing account ID (XXXXXX-XXXXXX-XXXXXX), only used to print the expected export table name."
  type        = string
  default     = null
}

variable "readonly_sa_account_id" {
  description = "account_id of the read-only service account (also used to pre-connect the app)."
  type        = string
  default     = "finops-helper-ro"
}

variable "billing_export_table" {
  description = "Full billing export table <project>.<dataset>.<table> to pre-connect. Default: derived from billing_account_id when that is set; without either the app needs a manual Connect."
  type        = string
  default     = null
}

variable "model" {
  description = "Gemini model ID for the chat agent. Empty keeps the app default; set it if the default is not available to the project."
  type        = string
  default     = ""
}

variable "vertex_ai_location" {
  description = "Vertex AI location used for the model (global or a region such as europe-west1)."
  type        = string
  default     = "global"
}

variable "recommender_locations" {
  description = "Comma-separated zones/regions to query for recommendations, for example <ZONE>,<REGION>. Empty disables them."
  type        = string
  default     = ""
}

variable "allow_public_access" {
  description = "Open the Cloud Run URL to the internet so people can use it directly in a browser, protected by the app login. Off by default."
  type        = bool
  default     = false
}

variable "invoker_members" {
  description = "Principals allowed to open the private Cloud Run service, for example user:<you@example.com>. Never public."
  type        = set(string)
  default     = []
}

variable "platform_image" {
  description = "Container image for Cloud Run. scripts/deploy.ps1 builds and passes this; the default is Google's hello image."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "django_superuser_username" {
  description = "Username of the first web login; its password is read from the admin-password secret."
  type        = string
  default     = "admin"
}
