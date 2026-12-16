variable "project_id" {
  description = "Project to create the demo resources in (normally the same project FinOps Helper analyses)."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a valid GCP project ID (6-30 chars, lowercase letters, digits, hyphens)."
  }
}

variable "region" {
  description = "Region for the regional resources (subnet, static IP, bucket, Cloud Run)."
  type        = string
  default     = "europe-west1"
}

variable "zone" {
  description = "Zone for the VM and the unattached disk; must be inside region."
  type        = string
  default     = "europe-west1-b"

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]-[a-z]$", var.zone))
    error_message = "zone must look like europe-west1-b."
  }
}

variable "create_vm" {
  description = "A tiny VM (e2-micro, no external IP): appears in Resources, produces CPU metrics, and generates a little billing."
  type        = bool
  default     = true
}

variable "generate_cpu_load" {
  description = "Run a light on/off CPU loop on the VM so the CPU metric is not flat zero. Set false to leave it idle (a candidate for an idle-VM recommendation)."
  type        = bool
  default     = true
}

variable "create_idle_disk" {
  description = "A 10 GB standard disk attached to nothing: a candidate for the idle-disk recommendation."
  type        = bool
  default     = true
}

variable "create_idle_ip" {
  description = "A reserved external IP attached to nothing: a candidate for the idle-IP recommendation. Reserved but unused IPs are billed."
  type        = bool
  default     = true
}

variable "create_bucket" {
  description = "A Cloud Storage bucket with a few small objects: shows up in Resources and the bucket-size metric."
  type        = bool
  default     = true
}

variable "create_cloud_run" {
  description = "A private, internal-only Cloud Run service running Google's hello image (scales to zero)."
  type        = bool
  default     = true
}

variable "create_bigquery_dataset" {
  description = "An empty labelled BigQuery dataset (free) so a second resource type shows in Resources."
  type        = bool
  default     = true
}
