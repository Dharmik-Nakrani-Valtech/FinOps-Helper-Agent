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

## Phase 4: web, Docker, platform
- **V15** Gemini via Vertex AI on Cloud Run: env `GOOGLE_GENAI_USE_VERTEXAI=TRUE`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION` and `roles/aiplatform.user` follow ADK/Gen AI SDK conventions from memory; not verified. The model id and its availability in `vertex_ai_location` (default `global`) are also unverified.
- **V16** ADK `Runner(agent, app_name, session_service)` + `run_async(user_id, session_id, new_message)` usage in `web/chat/agent_client.py` is unit-tested only for source extraction; a real model round trip has NOT been run.
- **V17** Cloud Run v2 resource arguments (`deletion_protection`, secret env refs) validated by `terraform validate`/plan only.
- Dockerfile, docker-compose and the entrypoint were NOT built or run (Docker is not installed on the dev machine); CI in Phase 5 is the first build.
- Auth is Django session login + CSRF (DRF `SessionAuthentication`); the PoC has no signup. Users live in ephemeral SQLite (`/tmp`) and are lost on instance restart; the first user is bootstrapped from `DJANGO_SUPERUSER_*` env vars (password from Secret Manager). Replace with IAP/SSO or Cloud SQL before any real use.
- Rate limits (20 chat/min, 5 onboard/min per user) use a per-instance in-memory cache, so they are per Cloud Run instance, not global.
- Onboarding config (project ID, SA email, table) is kept in the signed session cookie: not secret, but visible to the user's browser.
- In-memory ADK sessions are lost on restart and not shared across instances/workers; chat history is best-effort.
- The Cloud Run service is never public (public invokers are rejected by variable validation); the invoker list is explicit. Browser access to a private service needs IAP or an authenticated proxy: untested here.
- `mypy` covers `agent/` only; `web/` is checked by ruff and tests.
- The poc env takes `platform_sa_email` as an input; on first run apply the platform module first (`deploy_platform = true`) and then pass its `platform_sa_email` output.

## Design notes
- The only values substituted into SQL are the validated billing table name and fixed `group_by` expressions. Everything user-controlled (dates, limits, label key) is a query parameter.
- Citations show the billing table with the project ID masked.
- Dates are UTC; named periods end at yesterday (today is excluded as incomplete).

## Known limitations
- Billing export is not retroactive; history starts at enablement.
- Not tested against real BigQuery or a real Gemini call (no sandbox in Phase 2); fake backend returns synthetic data.
- tflint and Docker unavailable on the dev machine; checks deferred to CI.
- `.env.example` could not be created in this session (write blocked by a permission rule); env vars are documented in README.
