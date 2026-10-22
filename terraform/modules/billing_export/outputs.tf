output "expected_billing_table" {
  description = "Expected standard-export table (<project>.<dataset>.gcp_billing_export_v1_<account>), or null without billing_account_id. The table appears only after the export is enabled and data lands."
  value = var.billing_account_id == null ? null : join(".", [
    var.project_id,
    var.dataset_id,
    "gcp_billing_export_v1_${replace(var.billing_account_id, "-", "_")}",
  ])
}
