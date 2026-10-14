variable "customer_project_id" {
  description = "Sandbox customer project ID."
  type        = string
}

variable "platform_sa_email" {
  description = "Platform service account email."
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
