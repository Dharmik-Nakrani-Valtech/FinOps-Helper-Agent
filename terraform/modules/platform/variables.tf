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
  description = "IAM members allowed to invoke the service (for example user:<EMAIL> or group:<GROUP>). Empty = nobody; the service is never public."
  type        = set(string)
  default     = []

  validation {
    condition     = !contains(var.invoker_members, "allUsers") && !contains(var.invoker_members, "allAuthenticatedUsers")
    error_message = "Public invokers (allUsers / allAuthenticatedUsers) are not allowed."
  }
}

variable "allowed_hosts" {
  description = "Value for DJANGO_ALLOWED_HOSTS (comma-separated). Use the Cloud Run hostname once known."
  type        = string
  default     = ".run.app"
}

variable "csrf_trusted_origins" {
  description = "Value for DJANGO_CSRF_TRUSTED_ORIGINS (comma-separated, with scheme), e.g. https://<service>-<hash>.<region>.run.app."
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
