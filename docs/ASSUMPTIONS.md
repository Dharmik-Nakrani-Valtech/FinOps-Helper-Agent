# Assumptions, VERIFY items, known limitations

## VERIFY (not confirmed against current GCP/ADK docs)
- **V1** `roles/recommender.computeViewer` covers idle VM, idle disk, idle IP and machine-type recommenders. Confirm exact recommender IDs and roles in Phase 3.
- **V2** Whether `serviceusage.serviceUsageConsumer` is needed on the customer project for impersonated calls, or whether the platform project is used as quota project.
- **V3** `google` provider `~> 6.0` resource arguments validated only via `terraform validate`/plan, never applied.
- **V4** Partitioning of the standard usage cost export. SQL filters on `usage_start_time` only; if the table is ingestion-time partitioned, `_PARTITIONTIME` may be required for pruning. Check partitioning on a real export and the bytes billed.
- **V5** Standard export schema field names (`service.description`, `project.id`, `sku.description`, `labels`, `credits.amount`, `currency`) taken from the task brief, not checked against a live table.
- **V6** ADK: `Agent` from `google.adk.agents` with plain Python functions as tools, and `adk web <agents_dir>` (tested with google-adk 2.12.0; boots and lists the agent, no model call made). Default model id `gemini-2.5-flash` is unverified and configurable via `FINOPS_MODEL`.
- **V7** Impersonated token lifetime above 3600s needs an org policy; the helper caps at 3600.
- **V8** `maximum_bytes_billed` failures surface as a `GoogleAPICallError` subclass (assumed `BadRequest`); mocked only.

## Design notes
- The only values substituted into SQL are the validated billing table name and fixed `group_by` expressions. Everything user-controlled (dates, limits, label key) is a query parameter.
- Citations show the billing table with the project ID masked.
- Dates are UTC; named periods end at yesterday (today is excluded as incomplete).

## Known limitations
- Billing export is not retroactive; history starts at enablement.
- Not tested against real BigQuery or a real Gemini call (no sandbox in Phase 2); fake backend returns synthetic data.
- tflint and Docker unavailable on the dev machine; checks deferred to CI.
- `.env.example` could not be created in this session (write blocked by a permission rule); env vars are documented in README.
