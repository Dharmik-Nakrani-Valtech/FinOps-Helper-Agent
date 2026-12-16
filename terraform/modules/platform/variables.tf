variable "project_id" {
  description = "Platform project that hosts Cloud Run, Artifact Registry and the platform service account."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a valid GCP project ID."
  }
}

variable "region" {
  description = "Region for Cloud Run and Artifact Registry."
  type        = string
  default     = "europe-west1"

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]$", var.region))
    error_message = "region must look like europe-west1."
  }
}

variable "platform_sa_account_id" {
  description = "account_id of the platform service account (the identity that impersonates customer read-only SAs)."
  type        = string
  default     = "finops-platform"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.platform_sa_account_id))
    error_message = "platform_sa_account_id must be 6-30 chars: lowercase letters, digits, hyphens."
  }
}

variable "service_name" {
  description = "Cloud Run service name."
  type        = string
  default     = "finops-helper"
}

variable "repository_id" {
  description = "Artifact Registry repository ID."
  type        = string
  default     = "finops-helper"
}

variable "image" {
  description = "Container image to deploy. The default placeholder lets the first apply succeed before an image is pushed."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "enable_apis" {
  description = "Enable required APIs in the platform project."
  type        = bool
  default     = true
}

variable "invoker_members" {
  description = "IAM members allowed to invoke the service (for example user:<EMAIL> or group:<GROUP>). Empty = nobody, unless allow_public_access is set."
  type        = set(string)
  default     = []

  validation {
    condition     = !contains(var.invoker_members, "allUsers") && !contains(var.invoker_members, "allAuthenticatedUsers")
    error_message = "Do not list allUsers / allAuthenticatedUsers here; set allow_public_access = true to make the service public on purpose."
  }
}

variable "allow_public_access" {
  description = "Let anyone on the internet reach the Cloud Run URL (roles/run.invoker for allUsers). The app login (roles, lockout) is then the only gate. Off by default; may be blocked by an organisation policy."
  type        = bool
  default     = false
}

variable "allowed_hosts" {
  description = "Value for DJANGO_ALLOWED_HOSTS (comma-separated). localhost entries allow access through `gcloud run services proxy`."
  type        = string
  default     = ".run.app,localhost,127.0.0.1"
}

variable "csrf_trusted_origins" {
  description = "Value for DJANGO_CSRF_TRUSTED_ORIGINS (comma-separated, with scheme). Default covers `gcloud run services proxy` on port 8080."
  type        = string
  default     = "http://localhost:8080,http://127.0.0.1:8080"
}

variable "default_connection" {
  description = "Project the app is pre-connected to for every user (non-secret): project_id, sa_email and billing_table. Leave the defaults to require a manual Connect."
  type = object({
    project_id    = string
    sa_email      = string
    billing_table = string
  })
  default = {
    project_id    = ""
    sa_email      = ""
    billing_table = ""
  }
}

variable "recommender_locations" {
  description = "Optional, comma-separated zones (for example europe-west1-b,europe-west1-c) to query for recommendations; regions for the IP recommender are derived. Empty = discovered from the project's VMs, disks and addresses."
  type        = string
  default     = ""

  validation {
    condition     = var.recommender_locations == "" || can(regex("^[a-z]+-[a-z]+[0-9](-[a-z])?(,[a-z]+-[a-z]+[0-9](-[a-z])?)*$", var.recommender_locations))
    error_message = "recommender_locations must be comma-separated GCP zones or regions such as europe-west1-b,europe-west1-c (no spaces), or empty."
  }
}

variable "django_superuser_username" {
  description = "Username of the first web login; its password is read from the admin-password secret."
  type        = string
  default     = "admin"

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]{3,30}$", var.django_superuser_username))
    error_message = "django_superuser_username must be 3-30 chars: letters, digits, _ . -"
  }
}

variable "max_bytes_billed" {
  description = "Per-query BigQuery byte cap in bytes (FINOPS_MAX_BYTES_BILLED). 0 keeps the app default of 5 GiB. Raise it for a large (for example Detailed) billing export; each query is billed by bytes scanned."
  type        = number
  default     = 0

  validation {
    condition     = var.max_bytes_billed == 0 || var.max_bytes_billed >= 1073741824
    error_message = "max_bytes_billed must be 0 (default) or at least 1 GiB (1073741824)."
  }
}

variable "partition_mode" {
  description = "How the billing table is partitioned (FINOPS_PARTITION_MODE): ingestion (default, _PARTITIONTIME) or usage_start_time (partitioned by that column). Empty keeps the app default."
  type        = string
  default     = ""

  validation {
    condition     = contains(["", "ingestion", "usage_start_time"], var.partition_mode)
    error_message = "partition_mode must be empty, ingestion or usage_start_time."
  }
}

variable "model" {
  description = "Gemini model ID for the chat agent (FINOPS_MODEL). Empty keeps the app default. Use scripts/check_model.ps1 to find one your project can call."
  type        = string
  default     = ""
}

variable "vertex_ai_location" {
  description = "Location used for Gemini via Vertex AI."
  type        = string
  default     = "global"
}

variable "max_instances" {
  description = "Cloud Run max instances (cost cap)."
  type        = number
  default     = 2

  validation {
    condition     = var.max_instances >= 1 && var.max_instances <= 10
    error_message = "max_instances must be between 1 and 10."
  }
}

variable "enable_github_wif" {
  description = "Create a Workload Identity Federation pool/provider and deployer SA so GitHub Actions can push images without keys."
  type        = bool
  default     = false
}

variable "github_repository" {
  description = "GitHub repository allowed to authenticate, as <owner>/<repo>. Required when enable_github_wif = true."
  type        = string
  default     = null

  validation {
    condition     = var.github_repository == null || can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "github_repository must look like <owner>/<repo>."
  }
}

variable "github_allowed_ref" {
  description = "Only workflows running on this git ref may authenticate (so pull requests cannot push images)."
  type        = string
  default     = "refs/heads/main"

  validation {
    condition     = can(regex("^refs/(heads|tags)/[A-Za-z0-9_./-]+$", var.github_allowed_ref))
    error_message = "github_allowed_ref must look like refs/heads/main."
  }
}

variable "grant_cloud_build_roles" {
  description = "Give the Cloud Build identity the roles a source build needs (read the uploaded source, push to the image repository, write build logs). Newer projects, and projects whose organization removes default roles, give it none, so the first image build fails with 403 storage.objects.get. Set false to manage this yourself."
  type        = bool
  default     = true
}

variable "cloud_build_service_account_email" {
  description = "Service account the builds run as. Empty means the project's default Compute Engine service account (<project number>-compute@developer.gserviceaccount.com), which Cloud Build uses by default in newer projects. Set it when `gcloud builds get-default-service-account` shows another account."
  type        = string
  default     = ""

  validation {
    condition     = var.cloud_build_service_account_email == "" || can(regex("^[a-z0-9][a-z0-9-]*@[a-z][a-z0-9-]*\\.(iam\\.)?gserviceaccount\\.com$|^[0-9]+-compute@developer\\.gserviceaccount\\.com$", var.cloud_build_service_account_email))
    error_message = "cloud_build_service_account_email must be a service account email such as <name>@<project>.iam.gserviceaccount.com."
  }
}
