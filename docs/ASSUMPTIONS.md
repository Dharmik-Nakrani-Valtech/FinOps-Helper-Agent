# Assumptions, VERIFY items, known limitations

## VERIFY (not confirmed against current GCP/ADK docs)
- **V1** `roles/recommender.computeViewer` covers idle VM, idle disk, idle IP and machine-type recommenders. Confirm exact recommender IDs and roles in Phase 3.
- **V2** Whether `serviceusage.serviceUsageConsumer` is needed on the customer project for impersonated calls, or whether the platform project is used as quota project.
- **V3** `google` provider `~> 6.0` resource arguments validated only via `terraform validate`/plan, never applied.
- **V4 (resolved 2026-10-14)** Observed on a real export: table is DAY ingestion-time partitioned (no partition field). Queries now filter `_PARTITIONTIME >= start - 1 day OR IS NULL` plus `usage_start_time` (default `FINOPS_PARTITION_MODE=ingestion`); set `usage_start_time` for field-partitioned exports. A dry-run showed 0 bytes for a window with no ingested rows versus 96 bytes unpruned.
- **V5 (resolved 2026-10-14)** All templates (service/project/label grouping, trend, connectivity) compile against a real standard-export schema via BigQuery dry-run.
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
- **V22 (2026-10-21)** `terraform/modules/billing_export` creates only the export dataset and enables BigQuery. Turning on Cloud Billing export has no google provider resource that I know of (not confirmed against the provider docs), so it stays a manual Console step. The `gcp_billing_export_v1_<ACCOUNT_ID with _>` table name pattern in `expected_billing_table` is derived from the account ID, not read from docs. Validated with `terraform validate` and a mocked plan only; never applied.
- **V23 (2026-10-21)** `get_resource_metrics` metric types, kinds and units were read from docs.cloud.google.com/monitoring/api/metrics_gcp_c and _p_z (only part of each huge page was readable): `compute.googleapis.com/instance/cpu/utilization` (GAUGE DOUBLE, `gce_instance`, metric label `instance_name`), `cloudsql.googleapis.com/database/cpu/utilization` (GAUGE DOUBLE, `cloudsql_database`) and `storage.googleapis.com/storage/total_bytes` (GAUGE DOUBLE bytes, `gcs_bucket`, label `storage_class`). NOT confirmed: the resource label names (`database_id`, `bucket_name`, ...), so series are named from whichever of `instance_name`/`database_id`/`bucket_name` is present, else from all labels. Cloud Run `request_count` (DELTA, type prefix only inferred) was left out. Never run against a real project.
- **V24 (2026-10-21)** Metrics use 1-day alignment (`ALIGN_MEAN` and `ALIGN_MAX`, complete UTC days). Average is the mean of daily means (equal weight per day); peak is the highest daily maximum. Several series for one resource (for example one per storage class) are summed per day, so a bucket peak is a sum of per-class peaks. `roles/monitoring.viewer` is assumed to allow `timeSeries.list`. The proto-plus `alignment_period` must be a `timedelta` (a `{"seconds": ...}` dict silently becomes 0; covered by a test).
- **V25 (2026-10-21)** `get_inventory` calls `searchAllResources` with no `asset_types`, so it also returns non-billable metadata resources (for example enabled services). It is capped at 500 resources; counts cover only the returned ones when truncated.
- **V26 (2026-10-21)** `scripts/deploy.ps1` and `terraform/envs/single_project` were validated only by: PowerShell 5.1 parsing, unit checks of the secret helpers against a stubbed `gcloud` (no newline, value never printed, temp file removed, existing secrets untouched), `terraform validate`, and a mocked `terraform plan` (34 resources). The real flow (two-stage `-target` apply, `gcloud builds submit`, Cloud Run start) has never run against a real project. `gcloud billing projects describe` needs billing view permission, so a failed check only warns.
- **V27 (2026-10-21)** Cloud Build in a brand-new project may need extra roles on its default build service account; Terraform grants none. The script retries the build twice and then stops with a message. Unverified for fresh projects.
- **V28 (2026-10-22)** The coordinator + three specialists (cost_analyst, resource_analyst, optimization_advisor, ADK `sub_agents` with `transfer_to_agent`, google-adk 2.12.0) is tested end to end through the real ADK Runner with a scripted model only: routing, tool scoping, sources and the `agent` field work. NOT verified with real Gemini: routing quality, whether specialists hand over cross-domain questions sensibly or loop between peers, latency and Vertex AI cost (a routed question costs at least two model calls plus one per tool step). If routing is poor, tighten the specialist `description` texts in `agent.py`.
- **V29 (2026-10-22)** Logouts "within some time" are attributed to scale-to-zero: each new instance recreated `admin` with a random salt, so session auth hashes from the old instance no longer matched. Reproduced and fixed at the Django level (`tests/test_session_connection.py`: a recreated user with a random salt invalidates the cookie; the `bootstrap_admin` fixed salt does not). NOT confirmed on a real deployment (Cloud Run logs were not inspected); if you still get logged out early, check for secret changes and for another cause. Sessions are signed cookies, so they are readable (not encrypted) but not forgeable; the default connection (`FINOPS_DEFAULT_*`) is non-secret. The 24 hour age is counted from the last time the session cookie was written (login or connect), not from the last request.
- **V30 (2026-10-23)** A new project returned 404 NOT_FOUND for the default model `gemini-2.5-flash` in location `global` (it had worked in the earlier sandbox project). The cause is NOT confirmed: the model may have been retired, may not be offered to new projects, or may need a different location. The Vertex AI docs pages could not be read for lifecycle dates (navigation-only), so no replacement default was chosen. `scripts/check_model.ps1` finds a working model through the Vertex AI list and generateContent calls; its list call (`v1beta1/publishers/google/models`, `listAllVersions`) is from memory and was tested only against a stub. On a real project it returned 403 (the call is not tied to a project, so it now sends `x-goog-user-project`; whether that cures it is unconfirmed). When listing fails the script probes 7 guessed IDs (taken from Google docs page names, not confirmed) and prints Google's real error text. The model and location are now configurable (`-Model`, `-VertexLocation` -> `FINOPS_MODEL`, `GOOGLE_CLOUD_LOCATION`).
- **V31 (2026-11-03)** Access control: three roles (Viewer, Analyst, Administrator) are Django groups over custom permissions `chat.view_dashboard`, `chat.use_chat`, `chat.connect_project` (an unmanaged model, so no table). The API enforces them (DRF permission classes) and the page hides tabs. The user admin was hardened for delegated Administrators (no superuser flag, no individual permissions, roles only, no superusers visible, no self-delete). Covered by `tests/test_permissions.py`; never used with real users on a deployment. Existing non-superuser accounts created before this change have no role and lose access until assigned one. The Django admin itself still lets a staff Administrator edit any non-superuser account, including deactivating other Administrators.
- **V32 (2026-11-03)** Direct Cloud Run URL: opt-in `allow_public_access` (`-AllowPublicAccess`) grants `roles/run.invoker` to `allUsers`; the app login is then the only gate. Tested: Terraform mock plans (private by default, +1 resource when on, allUsers in `invoker_members` rejected), sign-in lockout (per username, 5 failures, 5 minutes, per-instance cache), the admin login redirecting to the same locked sign-in, password validators, and a same-origin HTTPS sign-in without `CSRF_TRUSTED_ORIGINS` (those are only needed for the localhost proxy). NOT verified on a real deployment: that Cloud Run accepts the allUsers binding in your project (an organisation policy can forbid it), real client behaviour behind Google's front end, and the effectiveness of a per-instance lockout when several instances run.
- **V14b (2026-10-15)** Asset type strings `container.googleapis.com/Cluster`, `run.googleapis.com/Service`, `cloudfunctions.googleapis.com/Function` (2nd gen) and `cloudfunctions.googleapis.com/CloudFunction` (1st gen) were read from docs.cloud.google.com/asset-inventory/docs/supported-asset-types (only the first 100000 characters of the page were read). Never exercised against a real project; whether `roles/cloudasset.viewer` returns all of them and what `state`/`location` look like for each is unverified.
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
- The UI (web/chat/static) was syntax-checked with node and served by runserver (pages and assets return 200), but NOT checked in a real browser (layout, dark mode, markdown rendering of real model output). The markdown renderer is minimal (tables, lists, bold/italic/code, headings).
- The poc env takes `platform_sa_email` as an input; on first run apply the platform module first (`deploy_platform = true`) and then pass its `platform_sa_email` output.

## Phase 5: CI/CD
- **V18** Workflows were validated only as YAML (parse + all actions SHA-pinned); they have NOT run on GitHub, and actionlint was not available. First CI run is the real test.
- **V19** Action pins: checkout v7.0.1, setup-python v7.0.0, setup-terraform v4.0.1, setup-tflint v6.3.2, setup-buildx v4.4.1, build-push v7.4.0, login-action v4.6.0, google-github-actions/auth v3.0.0. SHAs were read from the upstream tags via `git ls-remote` on 2026-10-14; inputs (for example `token_format`, `workload_identity_provider`) are from memory.
- **V20** gitleaks is installed as a CLI (v8.30.1) with a checksum from the same release, because `gitleaks-action` needs a license for organization repos. Release asset names (`gitleaks_<v>_linux_x64.tar.gz`, `..._checksums.txt`) were not downloaded to confirm. A local regex scan for common key patterns found nothing, but gitleaks itself was NOT run locally.
- **V21** WIF provider `attribute_condition` (repo + ref) and the `principalSet` member format follow Google's documented pattern from memory; unapplied.
- CI does not deploy to Cloud Run; it only publishes the image. Updating the service is a manual `terraform apply` (known limitation).
- `tflint` runs only the built-in terraform ruleset (no Google ruleset).

## Live validation (2026-10-14, sandbox project, Cloud Run + real billing export)
Resolved by a real end-to-end run (login, onboard, 3 sample questions, plus rightsizing and asset lookups):
- **V15/V16 resolved** Gemini via Vertex AI works with `GOOGLE_GENAI_USE_VERTEXAI=TRUE`, location `global`, model `gemini-2.5-flash`; the ADK `Runner` flow returns answers and sources.
- **V17 resolved** the Cloud Run v2 service and secret env references applied cleanly (secrets need a version before the service is created, so apply in two stages).
- **V2/V13 resolved (working)** impersonated BigQuery, Recommender and Asset calls succeed with `serviceUsageConsumer` and the `quota_project_id` client option. Not isolated, so "needed" is unproven.
- **V10 resolved (with caveat)** `roles/recommender.computeViewer` produced no PERMISSION_DENIED for idle VM, idle disk, idle IP and machine-type recommenders. All returned zero results, so the positive path is untested.
- **V4/V5 resolved** see Phase 2 notes above.
- Audit lines reach Cloud Logging as structured `jsonPayload` (tool, masked params, row_count, bytes_billed, latency_ms). Observed: a 30-day trend query billed 0 bytes (partition pruned); a one-month summary billed the 10 MB BigQuery minimum.

Still unverified because the sandbox has no data to exercise them:
- **V11** sign convention of recommender cost projections (no recommendations exist; the sandbox has no VMs, disks or IPs).
- **V12** wildcard locations for the Recommender list call (locations are still configured explicitly).
- **V14** asset label query syntax (`labels.key=value`) returned no results and no error; a positive match is untested.
- **V8** behaviour when `maximum_bytes_billed` is exceeded.
- The export has only 3 historic rows (Aug/Sep 2026), so trend and cost-driver answers are trivially small ("App Engine 0 INR").
- `/healthz` returns 404 on the Cloud Run URL (Google Frontend path handling); nothing uses it for probes. Use `/accounts/login/` for a liveness check.
- Browser access via `gcloud run services proxy` (localhost host and CSRF settings, Secure cookies on http://localhost) is untested; the proxy needs an interactive one-time component install.
- The first Cloud Build attempt returned PERMISSION_DENIED right after enabling the API; an identical retry minutes later worked (propagation delay).

## Design notes
- The only values substituted into SQL are the validated billing table name and fixed `group_by` expressions. Everything user-controlled (dates, limits, label key) is a query parameter.
- Citations show the billing table with the project ID masked.
- Dates are UTC; named periods end at yesterday (today is excluded as incomplete).

## Known limitations
- Billing export is not retroactive; history starts at enablement.
- Not tested against real BigQuery or a real Gemini call (no sandbox in Phase 2). The fake backend was removed on 2026-10-21; tests use Google-client doubles in `tests/fakes.py` injected through the `set_client()` seams.
- tflint and Docker unavailable on the dev machine; checks deferred to CI.
- `.env.example` could not be created in this session (write blocked by a permission rule); env vars are documented in README.
