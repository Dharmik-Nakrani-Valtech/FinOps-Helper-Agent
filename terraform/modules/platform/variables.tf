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

variable "database" {
  description = "The shared PostgreSQL database the web service and the notification job use, so findings decisions, budgets and notification state survive restarts and are seen by both. name and user are the database and user (created here when create_database is true). instance_connection_name is <project>:<region>:<instance> of an EXISTING Cloud SQL instance (its database and user must already exist, and the user's password goes in the <service>-db-password secret); leave it empty when create_database is true. With both empty/false the built-in SQLite file is used, which is lost on restart."
  type = object({
    instance_connection_name = string
    name                     = string
    user                     = string
  })
  default = {
    instance_connection_name = ""
    name                     = "finops"
    user                     = "finops"
  }

  validation {
    condition     = var.database.instance_connection_name == "" || can(regex("^[a-z][a-z0-9.:-]{4,60}:[a-z0-9-]+:[a-z][a-z0-9-]{0,96}$", var.database.instance_connection_name))
    error_message = "database.instance_connection_name must look like <project>:<region>:<instance>, or be empty."
  }

  validation {
    condition     = can(regex("^[a-z][a-z0-9_]{0,62}$", var.database.name)) && can(regex("^[a-z][a-z0-9_]{0,62}$", var.database.user))
    error_message = "database.name and database.user must be lowercase letters, digits and underscores, starting with a letter."
  }
}

variable "notify_schedule" {
  description = "Cron schedule (five fields, in notify_time_zone) on which a Cloud Run job runs `notify_findings --send`: new findings and budget alerts go to a chat webhook. Empty (default) creates nothing. Needs database.instance_connection_name, notify_allowed_hosts and the webhook URL added to the <service>-notify-webhook secret."
  type        = string
  default     = ""

  validation {
    condition     = var.notify_schedule == "" || can(regex("^\\S+( \\S+){4}$", var.notify_schedule))
    error_message = "notify_schedule must be a five-field cron expression such as \"0 8 * * 1\" (Mondays at 08:00), or empty."
  }
}

variable "notify_time_zone" {
  description = "Time zone for notify_schedule (an IANA name such as Europe/London)."
  type        = string
  default     = "Etc/UTC"

  validation {
    condition     = can(regex("^[A-Za-z][A-Za-z0-9_+/-]{1,60}$", var.notify_time_zone))
    error_message = "notify_time_zone must be an IANA time zone name such as Europe/London."
  }
}

variable "notify_allowed_hosts" {
  description = "Comma-separated domain allow-list for the webhook (FINOPS_NOTIFY_ALLOWED_HOSTS), for example hooks.slack.com. Required when notify_schedule is set; the app sends nothing to another host."
  type        = string
  default     = ""

  validation {
    condition     = var.notify_allowed_hosts == "" || can(regex("^[a-z0-9.-]+(,[a-z0-9.-]+)*$", var.notify_allowed_hosts))
    error_message = "notify_allowed_hosts must be comma-separated domain names without spaces or schemes."
  }
}

variable "notify_min_severity" {
  description = "Lowest finding severity to announce (FINOPS_NOTIFY_MIN_SEVERITY)."
  type        = string
  default     = "medium"

  validation {
    condition     = contains(["low", "medium", "high"], var.notify_min_severity)
    error_message = "notify_min_severity must be low, medium or high."
  }
}

variable "notify_include_titles" {
  description = "Include finding titles (which name resources) and budget amounts in the message (FINOPS_NOTIFY_INCLUDE_TITLES). Off by default: the message then carries counts and rule IDs only."
  type        = bool
  default     = false
}

variable "app_url" {
  description = "https URL of the web app, shown as the link in notification messages (FINOPS_APP_URL). Optional."
  type        = string
  default     = ""

  validation {
    condition     = var.app_url == "" || can(regex("^https://[A-Za-z0-9.-]+(/[^ ]*)?$", var.app_url))
    error_message = "app_url must be an https URL or empty."
  }
}

variable "create_database" {
  description = "Create a Cloud SQL for PostgreSQL instance (plus database, user, backups and the password secret) for the shared database. It costs money while it exists, about the price of a small VM even when idle. Leave database.instance_connection_name empty when this is true."
  type        = bool
  default     = false
}

variable "database_tier" {
  description = "Machine tier of the new instance. db-f1-micro is the cheapest and is shared-core: fine for a pilot, not covered by Cloud SQL's availability SLA. Use a db-custom-<vCPU>-<MiB> tier for production."
  type        = string
  default     = "db-f1-micro"

  validation {
    condition     = can(regex("^db-(f1-micro|g1-small|custom-[0-9]+-[0-9]+)$", var.database_tier))
    error_message = "database_tier must be db-f1-micro, db-g1-small or db-custom-<vCPU>-<MiB>."
  }
}

variable "database_version" {
  description = "PostgreSQL major version of the new instance. VERIFY with Google's current list of supported versions."
  type        = string
  default     = "POSTGRES_16"

  validation {
    condition     = can(regex("^POSTGRES_[0-9]{2}$", var.database_version))
    error_message = "database_version must look like POSTGRES_16."
  }
}

variable "database_availability" {
  description = "ZONAL (one zone, cheaper) or REGIONAL (a standby in another zone, roughly double the price)."
  type        = string
  default     = "ZONAL"

  validation {
    condition     = contains(["ZONAL", "REGIONAL"], var.database_availability)
    error_message = "database_availability must be ZONAL or REGIONAL."
  }
}

variable "database_disk_gb" {
  description = "Starting disk size in GB of the new instance; it grows automatically and cannot shrink."
  type        = number
  default     = 10

  validation {
    condition     = var.database_disk_gb >= 10 && var.database_disk_gb <= 1000 && floor(var.database_disk_gb) == var.database_disk_gb
    error_message = "database_disk_gb must be a whole number from 10 to 1000."
  }
}

variable "database_deletion_protection" {
  description = "Block deletion of the new instance (in Terraform and in Cloud SQL). Keep true: it holds the app's data. To remove everything, set false, apply, then destroy."
  type        = bool
  default     = true
}

variable "database_password_version" {
  description = "Counter for the generated database password. Raise it (2, 3, ...) and apply to generate and set a new one; restart the web service and re-run the notification job afterwards."
  type        = number
  default     = 1

  validation {
    condition     = var.database_password_version >= 1 && floor(var.database_password_version) == var.database_password_version
    error_message = "database_password_version must be a whole number of 1 or more."
  }
}
