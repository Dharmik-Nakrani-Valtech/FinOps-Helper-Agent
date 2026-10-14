# Assumptions, VERIFY items, known limitations

## VERIFY (not confirmed against current GCP docs)
- **V1** `roles/recommender.computeViewer` covers idle VM, idle disk, idle IP and machine-type recommenders. Confirm exact recommender IDs and roles in Phase 3.
- **V2** Whether `serviceusage.serviceUsageConsumer` is needed on the customer project for impersonated calls, or whether the platform project is used as quota project.
- **V3** `google` provider `~> 6.0` resource arguments (`google_bigquery_dataset_iam_member`, `google_project_service`) were validated only via `terraform validate`, not applied.
- **V4** Billing export dataset location/partitioning: standard usage cost export partitioning by `_PARTITIONTIME` vs `usage_start_time`.

## Known limitations
- Billing export is not retroactive; history starts at enablement.
- tflint and Docker unavailable on the dev machine during Phase 1; checks deferred to CI.
