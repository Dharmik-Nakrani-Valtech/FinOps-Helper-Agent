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
  description = "Project that holds the billing export dataset. Leave null (or set it to project_id) when the dataset is in the same project; set another project when the dataset already exists there (it is then only read, never created)."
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
  description = "Full billing export table <project>.<dataset>.<table> to pre-connect (not just the table name). Default: derived from billing_account_id when that is set; without either the app needs a manual Connect."
  type        = string
  default     = null

  validation {
    condition     = var.billing_export_table == null || can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]\\.[A-Za-z0-9_]{1,100}\\.[A-Za-z0-9_]{1,100}$", var.billing_export_table))
    error_message = "billing_export_table must be the FULL name <project>.<dataset>.<table>, for example my-project.my_dataset.gcp_billing_export_v1_XXXXXX_XXXXXX_XXXXXX."
  }
}

variable "billing_export_kind" {
  description = "Which Cloud Billing export the table is: standard (gcp_billing_export_v1_*) or detailed (gcp_billing_export_resource_v1_*, one row per resource). Only used to derive the expected table name from billing_account_id."
  type        = string
  default     = "standard"

  validation {
    condition     = contains(["standard", "detailed"], var.billing_export_kind)
    error_message = "billing_export_kind must be standard or detailed."
  }
}

variable "max_bytes_billed_gib" {
  description = "Per-query BigQuery byte cap in GiB. null keeps the app default (5 GiB). Raise it for a large (for example Detailed) billing export; each query is billed by bytes scanned."
  type        = number
  default     = null

  validation {
    condition     = var.max_bytes_billed_gib == null || (var.max_bytes_billed_gib >= 1 && var.max_bytes_billed_gib <= 1024)
    error_message = "max_bytes_billed_gib must be between 1 and 1024."
  }
}

variable "partition_mode" {
  description = "ingestion (default: the table is partitioned by load time) or usage_start_time (partitioned by that column). Empty keeps the default."
  type        = string
  default     = ""

  validation {
    condition     = contains(["", "ingestion", "usage_start_time"], var.partition_mode)
    error_message = "partition_mode must be empty, ingestion or usage_start_time."
  }
}

variable "recommender_roles" {
  description = "Recommender viewer roles for the read-only account, for example roles/recommender.cloudsqlViewer. The Recommendations tab names the exact permission it lacks for each recommender; scripts/find_recommender_roles.ps1 finds the role that contains it. roles/recommender.viewer (read-only, every recommender) is the simplest. Always include roles/recommender.computeViewer."
  type        = set(string)
  default     = ["roles/recommender.computeViewer"]

  validation {
    condition     = alltrue([for r in var.recommender_roles : can(regex("^roles/recommender\\.([A-Za-z]*Viewer|viewer)$", r))])
    error_message = "Only read-only recommender viewers are allowed: roles/recommender.<name>Viewer or roles/recommender.viewer."
  }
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
  description = "Optional, comma-separated zones (for example europe-west1-b,europe-west1-c) to query for recommendations; regions for the IP recommender are derived. Empty = discovered from the project's VMs, disks and addresses."
  type        = string
  default     = ""

  validation {
    condition     = var.recommender_locations == "" || can(regex("^[a-z]+-[a-z]+[0-9](-[a-z])?(,[a-z]+-[a-z]+[0-9](-[a-z])?)*$", var.recommender_locations))
    error_message = "recommender_locations must be comma-separated GCP zones or regions such as europe-west1-b,europe-west1-c (no spaces), or empty."
  }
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

variable "grant_cloud_build_roles" {
  description = "Grant the Cloud Build identity the roles a source build needs (see the platform module). Turn off only if your organization manages them."
  type        = bool
  default     = true
}

variable "cloud_build_service_account_email" {
  description = "Account builds run as; empty = the project's default Compute Engine service account. Check with: gcloud builds get-default-service-account --project <PROJECT_ID>."
  type        = string
  default     = ""
}

variable "database" {
  description = "Shared PostgreSQL database: name and user (created here when create_database is true). instance_connection_name is <project>:<region>:<instance> of an EXISTING Cloud SQL instance whose database and user already exist (add the user's password to the <service>-db-password secret); leave it empty when create_database is true. With neither, the built-in SQLite file is used, which is lost on restart."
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
}

variable "notify_schedule" {
  description = "Cron schedule (five fields) for the notification job: new findings and budget alerts to a chat webhook. Empty (default) creates nothing. Needs database, notify_allowed_hosts and the webhook URL in the <service>-notify-webhook secret."
  type        = string
  default     = ""
}

variable "notify_time_zone" {
  description = "IANA time zone for notify_schedule."
  type        = string
  default     = "Etc/UTC"
}

variable "notify_allowed_hosts" {
  description = "Comma-separated domain allow-list for the webhook, for example hooks.slack.com. Required when notify_schedule is set."
  type        = string
  default     = ""
}

variable "notify_min_severity" {
  description = "Lowest finding severity to announce: low, medium or high."
  type        = string
  default     = "medium"
}

variable "notify_include_titles" {
  description = "Include finding titles (which name resources) and budget amounts in the message. Off by default."
  type        = bool
  default     = false
}

variable "app_url" {
  description = "https URL of the web app, linked in notification messages. Optional."
  type        = string
  default     = ""
}

variable "create_database" {
  description = "Create a Cloud SQL for PostgreSQL instance (with database, user, daily backups and the password secret) for the shared database. It costs money while it exists. Leave database.instance_connection_name empty when true."
  type        = bool
  default     = false
}

variable "database_tier" {
  description = "Machine tier of the new instance (db-f1-micro is cheapest, shared-core, no availability SLA; use db-custom-<vCPU>-<MiB> for production)."
  type        = string
  default     = "db-f1-micro"
}

variable "database_version" {
  description = "PostgreSQL version of the new instance, for example POSTGRES_16."
  type        = string
  default     = "POSTGRES_16"
}

variable "database_availability" {
  description = "ZONAL or REGIONAL (a standby in another zone, about double the price)."
  type        = string
  default     = "ZONAL"
}

variable "database_disk_gb" {
  description = "Starting disk size in GB (10 to 1000); grows automatically, cannot shrink."
  type        = number
  default     = 10
}

variable "database_deletion_protection" {
  description = "Block deletion of the new instance. To remove everything, set false, apply, then destroy."
  type        = bool
  default     = true
}

variable "database_password_version" {
  description = "Raise (2, 3, ...) and apply to generate and set a new database password."
  type        = number
  default     = 1
}
