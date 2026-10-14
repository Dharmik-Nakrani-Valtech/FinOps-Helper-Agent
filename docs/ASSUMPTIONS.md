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

## Phase 3: Recommender and Asset Inventory
Confirmed against docs.cloud.google.com/recommender/docs/recommenders (checked 2026-10-14):

| Use | Recommender ID |
|---|---|
| Idle VM | `google.compute.instance.IdleResourceRecommender` |
| Idle disk | `google.compute.disk.IdleResourceRecommender` |
| Idle IP | `google.compute.address.IdleResourceRecommender` |
| Machine-type rightsizing | `google.compute.instance.MachineTypeRecommender` |

Permissions confirmed in the Compute docs for idle disk/IP: `recommender.computeDiskIdleResourceRecommendations.list` and `recommender.computeAddressIdleResourceRecommendations.list`.

- **V9** The idle-VM and machine-type `*.list` permission names (by naming pattern: `recommender.computeInstanceIdleResourceRecommendations.list`, `recommender.computeInstanceMachineTypeRecommendations.list`) were NOT read from docs.
- **V10** `roles/recommender.computeViewer` includes all four permissions above. Not confirmed (the roles page was too large to read); if the first live call returns PERMISSION_DENIED, fall back to a custom role with exactly those four permissions. This supersedes V1.
- **V11** Sign convention: the docs example shows `costProjection.cost.units: -50` over 2592000s (30 days). We treat a negative cost as a saving (`estimated_monthly_savings = -cost`) and only when the duration is exactly 30 days; other durations are returned raw with `estimated_monthly_savings = null`. The docs did not state the convention explicitly.
- **V12** Recommender `list` needs a concrete location (zone for VM/disk, region for IPs). A wildcard location is unverified, so locations come from `FINOPS_RECOMMENDER_LOCATIONS`. Auto-discovery (e.g. from Asset Inventory) is a future improvement.
- **V13** `quota_project_id` client option for impersonated Recommender/Asset calls (relates to V2).
- **V14** Asset `searchAllResources` query syntax (`labels.key=value`, `labels.key:*`) and the `asset_types` strings; Asset Inventory is eventually consistent. Required role `roles/cloudasset.viewer` assumed to suffice for `searchAllResources`.
- Cost projections can lag, differ from invoice amounts, and cover only the resources Google analyses; they are estimates.

## Design notes
- The only values substituted into SQL are the validated billing table name and fixed `group_by` expressions. Everything user-controlled (dates, limits, label key) is a query parameter.
- Citations show the billing table with the project ID masked.
- Dates are UTC; named periods end at yesterday (today is excluded as incomplete).

## Known limitations
- Billing export is not retroactive; history starts at enablement.
- Not tested against real BigQuery or a real Gemini call (no sandbox in Phase 2); fake backend returns synthetic data.
- tflint and Docker unavailable on the dev machine; checks deferred to CI.
- `.env.example` could not be created in this session (write blocked by a permission rule); env vars are documented in README.
