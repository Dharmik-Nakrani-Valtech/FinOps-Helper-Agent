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
- **V33 (2026-11-03)** Preflight now checks the identity Terraform really uses (application default credentials), not just that credentials exist: it reads the account through Google's tokeninfo endpoint and calls `projects.testIamPermissions` for 10 permissions (names from memory of the IAM reference; unsupported names would make the check warn and continue, not block). Tested against stubs only. Cause of the 403 that prompted it (identity lacking rights on the project) is inferred, not confirmed for your project.
- **V34 (2026-11-03)** Terraform state is now per project (workspace named after the project id) because reusing one local state across projects makes Terraform refresh, replace or destroy the first project's resources (seen as 403s on `[id=<old project>/...]`). Tested with the real Terraform CLI in a scratch copy (new project starts empty, old state untouched, re-run reuses the workspace, separate folders on disk). Existing deployments made before this still sit in the default workspace and must be copied in once (see DEPLOY_AND_RUN). `-BillingExportProject` was added for an export dataset in another project; not exercised against real projects.
- **V35 (2026-11-03)** Preflight now checks, via the BigQuery REST API with the Terraform identity, that the billing export dataset exists whenever the deploy is told not to create it, and lists the datasets it can see. Seen after a deploy used -UseExistingBillingDataset with the default name `billing_export`: Terraform created everything else, then failed with 404 on the dataset access grant. Tested against stubs only; the listing needs bigquery.datasets.list, and if it is denied the message says no datasets were visible.
- **V36 (2026-11-03)** A `terraform.tfvars` left in `terraform/envs/single_project` overrode the script's TF_VAR options (Terraform precedence: variable files beat environment variables): old dataset name, a bare billing table name, `platform_image` = Google's hello container, empty `model`. The script now refuses to run while such a file exists. `-DetailedExport` / `billing_export_kind` derive the Detailed export table name (`gcp_billing_export_resource_v1_*`). That the three SQL templates work on the Detailed export rests on its schema being a superset of the Standard export (only cost, credits, currency, usage_start_time, service, project, sku and labels are used); NOT tested against a real Detailed export, which is also much larger (the 5 GiB per-query byte cap applies).
- **V37 (2026-11-03)** Recommender locations: zonal recommenders (idle VM, idle disk, machine type) are now asked only about zones, and the address recommender only about regions (derived from zones when only zones are given), instead of every configured location for every type. When no locations are configured they are discovered with one Cloud Asset search over compute Instance, Disk and Address resources (first 500, cached 5 minutes), which needs `cloudasset.viewer` (already granted). That zonal types take zones and the address type a region is from V12, still unverified against the live API. A `.env` value that is not a zone or region (a pasted command such as `databricks -v`) made Connect fail; Terraform and the deploy script now reject such values early.
- **V38 (2026-11-04)** The Recommendations tab only covers the four Compute recommenders. A project with no Compute VMs, disks or addresses now gets an explained empty result (and a list of the resource types it does contain) instead of a configuration error. Other cost recommenders exist, with IDs read from docs.cloud.google.com/recommender/docs/recommenders: `google.cloudsql.instance.IdleRecommender`, `google.cloudsql.instance.OverprovisionedRecommender`, `google.run.service.CostRecommender`, `google.container.DiagnosisRecommender` (idle GKE clusters), `google.bigquery.table.PartitionClusterRecommender`, `google.bigquery.capacityCommitments.Recommender`, `google.storage.bucket.SoftDeleteRecommender`, `google.compute.image.IdleResourceRecommender`, `google.compute.commitment.UsageCommitmentRecommender` and the billing-account level `google.cloudbilling.commitment.SpendBasedCommitmentRecommender`. NOT confirmed for any of them: the location type (zone, region or global), the IAM role that can view them (the read-only account holds only `roles/recommender.computeViewer`), and the shape of the cost projection. None is wired in.
- **V39 (2026-11-04)** BigQuery failures are now classified (not found, forbidden, byte cap exceeded, wrong partition mode, other) and carry the first line of Google's reason with project IDs masked, because the generic message left users guessing. The classification relies on exception types and on message text (`bytes billed`, `_PARTITIONTIME`), taken from memory of BigQuery's error wording and tested with synthetic exceptions only; wording changes would fall back to the generic code. Masking was widened to the `project:dataset.table` form and made to skip Google service prefixes, so permission names such as `bigquery.tables.getData` stay readable. `-MaxBytesBilledGiB` and `-PartitionMode` expose `FINOPS_MAX_BYTES_BILLED` and `FINOPS_PARTITION_MODE`. A large Detailed export has not been measured against the default 5 GiB cap.
- **V40 (2026-11-04)** `scripts/check_recommenders.ps1` is the way to settle V38: it lists `recommendations?pageSize=1` for 13 candidate recommenders at `global` plus every location found by a Cloud Asset search (lowercased, capped at 12), and reports 200 (valid), 403 (valid, permission named), 400 (wrong location kind) or 404. It uses the caller's gcloud token with `x-goog-user-project`, not the app's service account, so a 403 shows what the CALLER lacks, not necessarily the app's read-only account. Tested against a stubbed Google API only; the Recommender and Cloud Asset REST paths are from memory of the API reference.
- **V41 (2026-11-04)** The Recommendations tab now queries 13 recommenders (the four Compute ones plus the nine from V38) in parallel (8 threads), ACTIVE items only, sorted by saving, cached 2 minutes. Compute recommenders keep zonal/regional routing (V12); the other nine are tried at `global`, multi-regions and regions found in the inventory (zones are turned into their region; capped at 16), and a 400/404 from Google means "does not apply here" and is ignored. Still unverified: the location kind and viewer role of each non-Compute recommender (use `scripts/check_recommenders.ps1`), that `InvalidArgument`/`NotFound` is how Google answers an unsupported location, and that `target_resources` is populated for every recommender (the field exists in google-cloud-recommender 2.23.0). `-RecommenderRoles` accepts any `roles/recommender.*Viewer`. Tested with synthetic clients and in a local browser run; never against live recommenders.
- **V42 (2026-11-04)** Network timeouts to Google APIs (`context deadline exceeded`): the deploy script now probes three Google API hosts before Terraform (warning only, because Terraform may use a proxy this check does not), retries `init`, `plan` and AUTO-APPROVED applies up to 3 times when the output matches a fixed list of network-error texts (a prompting apply is never captured, so its confirmation question stays visible), offers `-Parallelism`, and the single-project and test-resources environments set the google provider's `request_timeout` to 300 s (the provider accepts it; its default of 120 s is from memory). The cause of your timeout is inferred as network latency from the error text alone, not confirmed. Tested with stubs and `terraform validate`.
- **V43 (2026-11-04)** `scripts/find_recommender_roles.ps1` maps a missing permission to the narrowest read-only viewer role by reading `GET https://iam.googleapis.com/v1/roles?view=FULL&pageSize=1000` (all predefined roles with their permissions; the unqualified list returning predefined roles is from memory of the API reference) and keeping roles named `roles/recommender.<name>Viewer`, the only kind the deploy and Terraform accept. Tested against a synthetic catalogue only. A real denial from Google reads `Permission 'recommender.xxx.list' denied on resource '//recommender.googleapis.com/projects/<p>/locations/global/recommenders/<id>'`; the tab now shows only the permission name. The audit masker no longer treats dotted Google names such as `google.cloudsql.instance.IdleRecommender` as project IDs (a project ID is never the second part of a dotted name).
- **V44 (2026-11-04)** First real run of `scripts/find_recommender_roles.ps1` against Google (confirms V43: `GET iam.googleapis.com/v1/roles?view=FULL` returned 2,426 predefined roles with their permissions). Findings: the permission `recommender.runServiceCostRecommendations.list` is held by NO role named `roles/recommender.<name>Viewer`; it is in `roles/recommender.viewer`, `roles/recommender.editor`, `roles/recommender.admin` and in service roles such as `roles/run.viewer` (read access to Cloud Run configuration, which can include environment variables), `roles/cloudfunctions.viewer` and broad legacy roles. `roles/recommender.viewer` (298 permissions, read-only) covers all eight permissions that were denied in the first live Recommendations run (Cloud SQL idle and overprovisioned, Cloud Run, GKE diagnosis, BigQuery partition/cluster, BigQuery capacity commitments, Cloud Storage soft delete, Compute committed use). Per-product viewers that exist: `cloudsqlViewer`, `containerDiagnosisViewer`, `bigqueryPartitionClusterViewer`, the three `bigQueryCapacityCommitments*Viewer` roles and `billingAccountCudViewer` / `projectCudViewer`. Our role validation had required a capital-V `Viewer` suffix and so wrongly rejected `roles/recommender.viewer`; the deploy script, the customer module and the single-project environment now accept `roles/recommender.<name>Viewer` and `roles/recommender.viewer`, nothing broader. Whether the grant makes those recommenders return data is untested.
- **V45 (2026-11-05)** A connection made on the Connection tab was kept only in that user's own session cookie, so a Viewer (who cannot connect) saw "Onboard a customer project first" on every tab unless the deployment default (`FINOPS_DEFAULT_*`) was set, which Terraform does on Cloud Run but a local run does not. A successful connection by an Administrator is now also saved in the database (table `chat_sharedconnection`, one row, no secrets) and used for users without their own connection. On Cloud Run with the default SQLite database it is lost on restart; the Terraform default still covers that case.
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

## Rule checks (`run_finops_checks`, `agent/finops_agent/rules.py`)
Rules run in code over the existing read-only tools; the model only picks a check group. Findings carry evidence and
never a savings figure. Not yet exercised against a real project (unit tests use the Google-client doubles).
- **R1** Default thresholds are common FinOps starting points, NOT approved Valtech values: required labels
  `environment, owner, cost-center`; idle VM / Cloud SQL = average CPU below 5% and peak below 20% over 14 days
  (at least 7 days of data); unlabeled spend 20% or more; spend spike 30% and at least 50 in billing currency over
  the previous week. The Valtech FinOps owner must confirm them (VERIFY); override with the `FINOPS_*` variables in the README.
- **R2 (resolved 2026-12-09)** `get_resource_metrics` had a highest-first sort capped at 50, which would cut off the idle
  VMs. It now takes `order="lowest_first"`, which the utilization rules use; with more than 50 resources the busy end is
  cut and the result says so. Tested with doubles only; the sort is on the average of daily means.
- **R3** LBL-002 relies on the `(unlabeled)` group of the label query, which is capped at 25 rows; when truncated the
  share is partial and confidence is `low`. Label-spend matching is untested on real data (see V14).
- **R4** No rules yet for unattached disks, unused IPs, buckets without lifecycle rules or old snapshots: whether the
  needed asset attributes (disk `users`, bucket lifecycle) appear in `searchAllResources` is unverified. Google's
  idle-resource recommenders already cover disks and IPs.
- **R8 (2026-12-15)** Added SPEND-002 (one service above 60% of net spend, at least two services) and SPEND-003
  (credits above 20% of gross spend). Both read the same 30-day by-service summary, so they add one billing query to the
  spend group. Defaults are starting points, not approved values (`FINOPS_CONCENTRATION_PCT`, `FINOPS_CREDITS_PCT`; VERIFY
  with the Valtech FinOps owner). BigQuery concentration is covered by SPEND-002 whenever BigQuery is the top service.
  Tested with doubles only. Credits include every credit type in the export, so a promotional credit and a committed use
  discount credit look the same here.
- **R10 (2026-12-17)** Added SPEND-004, cost anomaly detection, in the spend group. A fixed template
  (`sql/cost_daily.sql`, tool `get_daily_cost_series`, not given to the model) returns net cost per day for the 25
  highest-spend services over the latest 29 complete days. The rule compares the latest day with the group's own typical
  day (median of the 28 days before it) and flags it when the excess is at least `min_amount` AND at least
  `anomaly_score` (default 4) robust spreads (1.4826 x median absolute deviation, never below 5% of the typical day).
  Median and MAD are used so earlier spikes do not hide a new one. Groups with fewer than 14 active baseline days are
  skipped (SPEND-001 covers new spend); only increases are flagged. The score, the 28-day baseline and the 5% floor are
  common statistical starting points, NOT approved Valtech values (VERIFY with the FinOps owner; env
  `FINOPS_ANOMALY_SCORE`, per-project override `anomaly_score`). Known limits: no weekday/weekend model (a weekend-heavy
  workload can look anomalous on its busy days); only the latest day is judged, so a spike seen the day before is not
  repeated, and the newest day's export rows can still be arriving (an under-count only hides, never invents, an
  anomaly). `ORDER BY`, `IS NOT DISTINCT FROM` and the day bucketing in `cost_daily.sql` are untested against a real
  billing export (doubles only). It overlaps SPEND-001 when a weekly rise is driven by one big day; both can fire.
- **R9 (2026-12-15)** Still NOT added, because their data is unverified (R4): unattached disks, unused IPs, old
  snapshots, buckets without lifecycle rules, commitment (CUD) coverage. Adding them means checking that
  `searchAllResources` returns the needed attributes (e.g. disk `users`, bucket lifecycle) on a real project first.
- **R10 (2026-12-15)** Per-project rule settings. Thresholds and required labels can be saved per connected project
  (table `chat_rulesettings`, one row per project, keys given only; migration 0003). Precedence: saved project
  settings, then `FINOPS_*` variables, then defaults. They apply to the Checks tab, the executive summary and the
  AI advisor. Anyone with dashboard access reads them; only a role with `connect_project` (Administrator) saves, because
  they change what is flagged for every user of that project. Values are validated on save and again on use; a stored
  value that no longer validates is ignored (logged, project ID masked) and the defaults apply. The project is the
  connected project's ID, so the same settings follow whichever user is connected to it. Not done: a change history
  (only the last editor is stored), approval workflow, and per-user settings. The advisor path relies on a context
  variable reaching the tool call in the same way the connected project does (see `use_settings`); it is unit tested
  only for the dashboard path, so verify that the chat advisor shows the saved thresholds (VERIFY). The Connection-tab
  form was not viewed in a browser.
- **R5** Rules use CPU only; memory needs the Ops Agent and is not available through the current metrics tool.
- **R6** A cap on chained tool calls per question is only requested in the advisor prompt ("a few times"). A hard
  limit through ADK's run configuration was not verified, so it is not implemented (VERIFY).

- **R7** The dashboard Checks tab (`/api/dashboard/checks`, no LLM) was written without a browser: the script was only
  bracket-balance checked (node was not available) and the layout, dark mode and severity colours were NOT viewed. It
  loads on first open like Recommendations, so each user's first visit runs the rules once (several billing,
  inventory and monitoring calls); the per-user limit is `FINOPS_CHECKS_RATE`. Thresholds are shown read-only in the
  tab; they are deployment settings, not per-user or per-customer (see the multi-customer note in the review).

## Cost change drill-down (`explain_cost_change`, `sql/cost_drilldown.sql`)
Takes one service, project or SKU and splits its change (latest window vs previous) by the other two dimensions, with
each contributor's share of the change. Facts are computed in code; the model only quotes them.
- **D1** The query uses a window function over aggregates (`SUM(SUM(...)) OVER (PARTITION BY currency)`) so shares are
  exact even when only the top rows are read. It has NOT been run against real BigQuery (unit tests use a mock client);
  validate with a dry-run on the sandbox export before relying on it (VERIFY).
- **D2** It shows what contributed to a change, not why it happened. The prompt tells the model not to guess a cause.
- **D3** Only service, project and SKU are supported. Location would need the export's `location` fields (not verified),
  and a label breakdown needs a label key; both are left out on purpose.
- **D4** Each call makes two queries (one per breakdown dimension), so it bills about twice a trend query (BigQuery's
  10 MB minimum each, capped by `FINOPS_MAX_BYTES_BILLED`). The prompt allows at most two groups per question.
- **D5** The group value must match the name the cost tools return exactly; a misspelling returns `NO_DATA`.

## Agent evals (`tests/eval_cases.py`, `eval_lib.py`, `test_evals_offline.py`, `test_evals_live.py`)
Golden questions check routing, the first tool call and its arguments, that every number in an answer appears in a
tool response, that no savings are claimed without a tool-provided figure, and the Source line.
- **E1** The live run against the real model has NOT been executed yet (no credentials in the authoring session). The
  offline part (case validity, checkers, ideal scripted model through the real Runner) is what CI runs. Expect the first
  live run to show prompt or tool-description gaps; review each failure before changing a case.
- **E2** Grounding is strict: a figure the model derives itself (a total, a percentage it computes) is reported as not
  found in a tool response, which matches the "never compute" prompt rule but may flag harmless rounding such as "1.1K".
- **E3** Only the first data-tool call is checked, so a correct answer reached through a different but valid first call
  is a failure until the case lists that call as an alternative.
- **E4** Live runs send the questions (synthetic data only) to Vertex AI with the runner's own credentials; keep them out
  of CI unless a dedicated, approved evaluation project and service account exist.

## Executive summary (`report.py`, Checks tab download)

- **S1 (VERIFY)** The report has not been run against real data or opened as a file; the section layout is untested outside the fakes.
- **S2** Markdown only. No PDF: it would add a rendering dependency, and a `.md` converts to Word or PDF anywhere.
- **S3** Fixed content: spend by service for the last 30 days, week-over-week change, rule findings (top 5 by severity) and Recommender savings. No parameters, so every summary is comparable.
- **S4** A source that fails becomes a "Not available" section and is listed in `unavailable`; the report is never silently shorter.
- **S5** Savings come only from the Recommender API projection. The report never estimates or adds up savings across currencies.
- **S6** One summary calls every dashboard data source (billing twice, inventory, Monitoring, Recommender), so it has its own limit, `FINOPS_REPORT_RATE` (default 4/min). It is not cached.
- **S7** Resource names and evidence come from the customer project, so the text is flattened to one line and truncated. The browser saves it as a file and never renders it as HTML.

## Month-end forecast (`forecast_month_end`, Overview card)

- **F1 (VERIFY)** Never run against real billing data; only the doubles. The date logic (month length, first day of the
  month, complete days only) is unit tested with a pinned clock.
- **F2** Straight-line only: month to date plus the daily rate times the days left. The result is a range between two
  rates (last 7 complete days, month so far), not a confidence interval. Seasonality, weekends, planned changes, one-off
  charges and credits that end are not modelled, and the tool and prompt say so. No budget comparison: no budget figure
  exists in the app.
- **F3** Net cost per currency, never summed across currencies. Grouped by project so the 25-row query cap rarely cuts
  off part of the total; when it does, `truncated` is true and the totals are stated as partial.
- **F4** Two billing queries per call (recent days, month so far), each the same cost as a summary query.
- **F5** UTC usage days, not invoice months: late-arriving usage, taxes and invoice adjustments can make the invoice
  differ. Credits in the export may be applied late in the month, which would make a mid-month rate misleading (VERIFY
  with a real export).
- **F6** The Overview card was not viewed in a browser.

## Scheduled notification (`notify.py`, `manage.py notify_findings`)

This is the app's only outbound write path. It is off until a webhook and an allow-list are configured, and it has had
NO security review yet: get one from the Valtech security owner before enabling it for a customer (VERIFY).
- **N1** Controls: the webhook URL is a secret read from `FINOPS_NOTIFY_WEBHOOK_URL` only (supply it from Secret Manager;
  it is never stored in the database, shown in the UI, or logged and is kept out of error messages). https only, host must
  match `FINOPS_NOTIFY_ALLOWED_HOSTS` on a dot boundary (no default list), no credentials, no custom port, no IP
  addresses, no redirects, 10 second timeout, fixed JSON body `{"text": ...}` built in code.
- **N2** Data leaving the app: by default only the masked project ID, counts per severity and rule IDs. Finding titles
  (which name resources or services) are opt-in with `FINOPS_NOTIFY_INCLUDE_TITLES=1`. No savings figures, no evidence
  text, no label values.
- **N3** The body shape `{"text": ...}` is what Slack-style incoming webhooks accept. Whether a Microsoft Teams
  webhook or Workflows URL accepts it is NOT verified (VERIFY); Teams may need a different payload.
- **N4** "New" means the finding's fingerprint (rule ID plus resource, or the digit-free title for group findings) was not
  reported on the last successful send; stored in `chat_notifystate` (fingerprints only). A failed send stores nothing, so
  the findings are retried. Findings of a rule that could not run are kept, so a data outage does not make them look new.
  A finding that disappears and returns is reported again. The first run reports everything at or above the severity.
- **N5** Dry run by default; `--send` posts. Severity floor `FINOPS_NOTIFY_MIN_SEVERITY` (default `medium`).
- **N6 (updated 2026-12-17)** The schedule is in Terraform (`terraform/modules/platform`), OFF by default: a Cloud Run job
  (same image, command `python web/manage.py notify_findings --send`, runs as the platform SA, no retries) started by a
  Cloud Scheduler job through the Cloud Run Admin API with OAuth as a dedicated scheduler SA that holds `roles/run.invoker`
  on that one job only. See N8 to N12. The command checks the deployment's connected project only, with that project's
  saved rule settings (R10).
- **N7** Never run against a real webhook or project; tested with the Google-client doubles and a mocked HTTP opener.
  Slack or Teams rate limits and message size limits were not checked (messages are capped at 1500 characters).

- **N8** Needs a shared database. The web service's default SQLite file is per instance and lost on restart, so a job
  would start from an empty one: no "already notified" state (every finding announced as new on every run) and none of the
  budgets, accepted risks or saved rule settings. Terraform therefore refuses (precondition) to create the job unless a
  database is configured, either created by Terraform (`create_database`, see DB1 to DB8) or an existing Cloud SQL for
  PostgreSQL instance (`database.instance_connection_name`; its database and user must exist and its password goes in the
  `<service>-db-password` secret). The web service then uses it too (env `DJANGO_DB_*`, socket
  `/cloudsql/<connection name>`, `roles/cloudsql.client` on the platform SA). Migrations run when the web service starts,
  so deploy the service before the first scheduled run.
- **N9** New secret container `<service>-notify-webhook` for the webhook URL (value added out-of-band, never in Terraform
  state), readable by the platform SA and exposed only to the job, not the web service. `notify_allowed_hosts` is required
  (second precondition): without an allow-list the app sends nothing.
- **N10 (VERIFY)** Not yet applied to a real project. To confirm against Google's current docs: that `roles/run.invoker`
  includes permission to execute a Cloud Run job; that Cloud Scheduler can call `run.googleapis.com/v2/.../jobs/<job>:run`
  with an OAuth token for that account and that its service agent needs nothing extra; that Cloud Scheduler is available
  in the chosen region; that `roles/cloudsql.client` can be limited to one instance; and the exact `google_cloud_run_v2_job`
  arguments of provider 6.x (`terraform validate` passes; no plan or apply was run).
- **N11** No retry: a failed run is simply missed until the next schedule, because a retry after a delivered message
  could post it twice (the "sent" state is stored after the post). A run that posts but then fails to save its state would
  announce the same findings again next time. Failures show in the job's execution logs; there is no alert on them yet.
- **N12** The job needs the web service's settings but not its secrets: it gets `DJANGO_SECRET_KEY` (the app's settings
  require it) and the webhook URL, not the admin password. It checks the deployment's default connection
  (`FINOPS_DEFAULT_*`) or the connection an administrator saved in the app, which the shared database holds.

## Shared database (`terraform/modules/platform`, `create_database`)
Optional Cloud SQL for PostgreSQL created by Terraform. Validated with `terraform validate` and `fmt` only; no plan,
apply, connection or migration was run.
- **DB1** Password: generated by an ephemeral `random_password` and passed to the database user (`password_wo`) and to
  Secret Manager (`secret_data_wo`) as write-only values, so it is not in the plan, state or outputs. This needs Terraform
  1.11 or later (the module now requires it, and the new `random` provider; run `terraform init`, which updates the
  tracked `.terraform.lock.hcl` of the env you use; `poc` and `test_resources` locks are not updated). Rotation: raise
  `database_password_version`; the web service and job read `latest` at start, so restart/re-run them. If an apply
  fails between creating the user and the secret version, the stored password may not match the database: raise the
  version and apply again (VERIFY the write-only arguments behave this way on a real apply).
- **DB2** Network: public IPv4, no authorized networks, TLS required (`ssl_mode = ENCRYPTED_ONLY`) and
  `connector_enforcement = REQUIRED`, so only Cloud SQL's connector can connect; Cloud Run uses it through the
  `/cloudsql` socket and the platform SA's `roles/cloudsql.client`. No VPC or private service access. VERIFY that Cloud
  Run's built-in connection satisfies connector enforcement, and decide whether Valtech or the client requires a private IP
  (which would need a VPC, private services access and Direct VPC egress, not built here).
- **DB3** Defaults chosen for a pilot, not production: `db-f1-micro` (shared-core, no availability SLA), one zone, 10 GB
  disk that autoresizes, `POSTGRES_16` (VERIFY it is a currently supported version), backups at 02:00 UTC with 7
  retained and 7 days of point-in-time recovery, maintenance Sundays 03:00 on the stable track. Cost is not estimated here;
  check Google's pricing. The instance bills while it exists, even idle.
- **DB4** Deletion protection is on (Terraform and Cloud SQL). Removing the stack needs `database_deletion_protection =
  false`, an apply, then destroy. An instance name cannot be reused for about a week after deletion (VERIFY the period).
- **DB5** Permissions of the created user inside the database are not set by Terraform. On PostgreSQL 15 and later the
  `public` schema is not writable by ordinary users; whether Cloud SQL's built-in user can create the app's tables
  there is UNVERIFIED. If the first `migrate` fails with "permission denied for schema public", connect as the `postgres`
  user (Cloud SQL Studio) and run `GRANT ALL ON SCHEMA public TO finops;`. A Terraform-managed grant would need the
  PostgreSQL provider and a connection from where Terraform runs, which is not set up.
- **DB6** The data (finding decisions, accepted-risk notes, budgets, history, notification state, user accounts) now
  persists. Treat the instance as holding client-related data: backups, access to Cloud SQL Studio and IAM on the
  instance are the project's to control. No customer-managed encryption key and no audit log review were set up.
- **DB7** Existing SQLite data is NOT migrated: switching `create_database` on starts with an empty database (the first
  admin user is recreated from the admin-password secret; other users and all saved settings must be re-entered).
- **DB8** The app was not run against PostgreSQL in this session; the migrations were hand-written and only exercised
  on SQLite in tests (the Docker image already installs the `postgres` extra).

## Check history (`web/chat/history.py`, Checks tab "History")

- **H1 (VERIFY)** Not run against a real database or project; tested with the Google-client doubles and the test database.
  The History table in the Checks tab was not viewed in a browser. Migration 0005 was written by hand (run
  `makemigrations --check`).
- **H2** Stored per project in `chat_checkrun`: the time, the source (dashboard or scheduled), and a compact list of
  findings (fingerprint, rule ID, severity, title, resource name) plus the rules that could not run. Titles and resource
  names are the same text the Checks tab shows; there are no secrets, no evidence text and no savings. They do sit in the
  app's database, which on Cloud Run with the default SQLite is ephemeral (lost on restart; use Postgres to keep history).
- **H3** Only successful runs of ALL checks are stored, because a partial run would make the other groups' findings
  look resolved. Dashboard runs are stored at most once per `FINOPS_HISTORY_MIN_MINUTES` (default 60, max 1440, 0 = every run);
  the scheduled command (`notify_findings --send`) always stores its run. A dry run stores nothing.
- **H4** New and resolved compare each run with the one before it by fingerprint (rule plus resource, or the digit-free
  title). A rule that could not run in either run is left out of both counts. A finding that goes away and returns counts
  as resolved, then new.
- **H5** The newest 200 runs per project are kept and the newest 30 shown. Runs are not deleted when a project is
  disconnected, and there is no export or per-finding "first seen" view yet.
- **H6** A storage failure is logged and swallowed, so it can never break the Checks response or the scheduled job.
  History is shared by everyone connected to the project, the same as the rule settings.

## Budget alerts (`finops_agent/budget.py`, Connection tab "Monthly budget", forecast card)
A monthly budget per project and currency, compared in code with the month-end forecast range. Tested with doubles and
the Django test client only; the page was not tried in a browser and no real webhook was called.
- **BA1** The forecast is a straight-line range, not a prediction (see F1 to F6), so the status describes the range:
  `exceeded` (spend so far is already above the budget), `over` (even the low end is above), `at_risk` (only the high end
  is above, so it depends on which daily rate continues), `ok`. There is no "percent of budget" warning level; whether
  Valtech wants one (for example at 80%) is a FinOps-owner decision (VERIFY).
- **BA2** Budgets are net cost (after credits), one per currency, never converted between currencies. A budget in a currency
  with no spend shows "No data", never "within budget". A truncated forecast (more projects than returned) understates
  spend, so an `ok` can be wrong in that case; the forecast card already says when totals are partial.
- **BA3** Saved per project by users who may connect projects; every user of the project sees the status. The save replaces
  the whole set in one transaction. The budget is a plain number a person typed, not a source of truth from Google Cloud
  Billing Budgets, which this app does not read.
- **BA4** The scheduled notification (`notify_findings`) adds one alert per currency, month and level, remembered in the same
  state as findings (keys `BUDGET:<currency>:<month>:<level>`). Rising to a worse level alerts again; falling back and
  rising again alerts again; a new month alerts again. If the forecast fails, alerts already sent are kept (not repeated).
  Without budgets the forecast is not read at all.
- **BA5** Amounts are financial data: by default the message says only that the projection is or may be above the budget.
  Amounts and the projected range are included when `FINOPS_NOTIFY_INCLUDE_TITLES` is on (the same opt-in as finding
  titles). The webhook rules are unchanged (https, allow-listed host, no redirects).
- **BA6** Alerts only fire when the notification job runs, which nothing in Terraform schedules yet; the forecast card
  shows the status whenever the Overview tab is opened. Budgets are stored in the app database, so they are lost on
  restart until a persistent database is configured.

## Finding workflow (`web/chat/workflow.py`, Checks tab "Triage")
Team decisions about a finding: status (open, in progress, accepted risk, marked fixed), owner, note and an https ticket
link, saved per project in `FindingState`, keyed by the finding fingerprint (the same one the notification uses). Tested
with the Django test client and doubles only; the page was not tried in a browser.
- **W1** The rules still decide what exists and how severe it is on every run. A decision only annotates a finding; it never
  hides, re-rates or suppresses it on the Checks tab (the status filter is a view, not a suppression). Not a policy
  exception process: whether an accepted risk needs sign-off or an expiry date is a Valtech decision (VERIFY).
- **W2** Accepting a risk requires a written reason. There is no expiry or re-review date yet, so an acceptance stays until
  someone changes it. Changes are logged (masked project, user id, fingerprint, status) and each row keeps who and when;
  there is no per-change history table.
- **W3** "Marked fixed" is not trusted: while the rules still flag the finding it shows as "Fixed, still detected". Billing
  and the 14-day CPU window lag, so this is normal for a few days; there is no grace-period cut-off. A fixed finding that is
  gone counts as "confirmed fixed". In-progress or accepted findings that are gone count as "no longer flagged".
  Findings of a rule that did not run (skipped) are never counted as fixed or gone.
- **W4** Fingerprints ignore numbers in group findings (for example "12 of 40 disks lack labels"), so a decision follows
  the finding as its numbers move. A resource that is renamed or recreated is a new finding. Two different group findings
  of the same rule whose titles differ only by digits share one fingerprint (same limitation as notifications).
- **W5** New permission `chat.triage_findings`, granted to the Analyst and Administrator roles when they are first created.
  Existing deployments keep their groups as they are (roles are never overwritten), so an administrator must add the
  permission to existing Analyst/Administrator groups in /admin/; superusers have it. Viewers can read decisions only.
- **W6** Notes and owners are free text shown to everyone with dashboard access to that project; control characters are
  stripped and the page renders them as text only. Do not put secrets or customer-confidential detail in a note. Ticket
  links must be https; nothing is fetched from them, no Jira/ServiceNow integration exists.
- **W7** Scheduled notifications skip findings accepted as a risk (they still appear on the Checks tab and in history). If
  the acceptance is later cleared, the finding is announced as new again. Everything is stored in the app database, so it
  is lost on restart until a persistent database is configured (see the Terraform gaps).

## Bash scripts (`scripts/deploy.sh`, `scripts/run.sh`)

- **B1 (VERIFY)** `deploy.sh` is a port of `deploy.ps1` (same stages, checks, retries and TF_VAR settings). It was exercised only
  against stand-in `gcloud`, `terraform`, `curl` and `openssl` commands (plan only, full flow, retry after a timeout, argument
  errors) on macOS bash 3.2; it has NEVER deployed a real project. Do a `--plan-only` first, then compare with `deploy.ps1`.
- **B2** Differences: options are kebab-case; repeatable `--invoker-member` and `--recommender-role`; the permission and
  dataset pre-checks use `curl` and plain text parsing of the JSON answers (no `jq` or Python needed), and fall back to a
  warning when an answer cannot be read, as in PowerShell. The secret value goes to `gcloud` on stdin (no temp file).
- **B3** `run.sh` (`local`, `check`, `proxy`, `logs`, `notify`) was run for its argument handling and the Cloud Run
  commands with a stand-in `gcloud`; `local` and `check` need Python 3.12 and were not run on this machine (3.9 only).
- **B4** The docs mention three other PowerShell helpers (`check_model`, `find_recommender_roles`, `check_recommenders`); they
  are not in `scripts/` of this checkout, so there is no bash version (and the docs point at files that are missing). Shell scripts need LF line endings (`.gitattributes`); they are not linted by CI (no shellcheck step).

## Voice assistant in the AI chat (`app.js`, "voice" block)

- **A1 (VERIFY)** Never tried in a browser (no browser on the dev machine). The script was parsed with JavaScriptCore; the
  pure helpers (command words, text prepared for speech) were run there; the listen/send/speak loop was reviewed by hand
  only, with no fake speech engine. Test it in Chrome or Edge before relying on it. Dictation needs `SpeechRecognition` /
  `webkitSpeechRecognition` (not in Firefox); reading aloud needs `speechSynthesis`. Controls that the browser cannot
  support stay hidden.
- **A2 Privacy** Recognition is done by the browser's speech service, not this app. In some browsers (Chrome is the known
  case) the audio goes to the vendor's cloud; I did not verify each browser. The page says so. The app never receives audio,
  only the text of a question. Valtech should confirm whether speaking client questions this way is acceptable; if not,
  remove the Call button (the `hidden` handling at the top of the voice block).
- **A3 It works like a phone call.** One "Call" button (shown only when the browser can both listen and speak) rings
  (short tones from the browser's audio, no files), the assistant greets you aloud, then you simply talk and it answers
  aloud until you hang up. A call card in the corner shows the state (calling, listening with a pulsing microphone and the
  words heard so far, thinking, speaking, muted), a call timer, Mute, Skip (cuts the assistant off, only while it speaks)
  and End call. The card is outside the tabs, so it stays visible if you switch tab. There is no separate dictation button.
  "Read answers aloud" (off by default, remembered in `localStorage`) still applies to typed questions.
- **A4 Cost and safety limits.** Each spoken question is a model call and, like a real call, there is NO review or cancel
  step before it is sent (the earlier 2.5 second window was removed on request); a misheard question is still asked. So: an
  explicit start by clicking Call, at most 20 questions and 15 minutes per call, "Are you still there?" after one silence
  and a spoken goodbye plus hang-up after two, hang-up on any recognition error, Escape or End call always hangs up, and the
  assistant never listens while speaking (no echo). The chat rate limit (`FINOPS_CHAT_RATE`) still applies. Spoken questions
  appear in the chat log like typed ones. Talking over the assistant (barge-in) is not supported; use Skip.
- **A5 Voice commands.** Only a whole utterance counts: "goodbye", "hang up", "end call" or "stop" (hang up), "never mind"
  (ignored, nothing is asked), "repeat" or "say that again" (re-read the last answer). A question that merely contains "stop" is sent as a question. English phrases only.
- **A6 Speech text.** Markdown, code blocks, table pipes and the `Source:` line are not spoken (tables become comma-separated
  cells); at most 1500 characters are read, then "The rest of the answer is on screen." Sources stay on screen only. Numbers
  and currency are read by the browser's voice and may sound odd. A voice list and speed (0.7 to 1.5) are offered, filtered to
  the browser language, and remembered in the browser. Recognition and the default voice follow the browser's language, so
  non-English speech was not checked.
- **A7** No server change, no new endpoint and no new dependency. The app sets no CSP or Permissions-Policy, so the
  microphone prompt appears for the app's own origin; a later header such as `microphone=()` would silently disable dictation.
  Not done: wake word, server-side speech (Google Speech-to-Text / Text-to-Speech), spoken sources, interrupting the voice
  by talking over it.

## Cloud Build roles (`terraform/modules/platform`, stage 1)

- **C1 (VERIFY)** Not planned or applied against a real project: `terraform validate` passes and the scripts were run with
  stand-in tools, but the project number lookup (`data.google_project`) and the three bindings were never applied. Run
  `-PlanOnly` first: it should add three IAM bindings and no destroys.
- **C2** The three grants for the build account (default: `<project number>-compute@developer.gserviceaccount.com`):
  `roles/storage.objectViewer` (read the uploaded source), `roles/logging.logWriter`, and `roles/artifactregistry.writer`
  on the one image repository. Whether these three are exactly what `gcloud builds submit --tag` needs is from the failure
  seen on a real project (storage.objects.get denied) plus general knowledge of Cloud Build; confirm against Google's current docs.
- **C3** `storage.objectViewer` is project-wide, because the `<project>_cloudbuild` bucket is created by the first build and a
  binding cannot name it before that. It lets the build account read objects in all of this project's buckets. A bucket-scoped
  grant, or an IAM condition on the bucket name, would be narrower; not done because it is unverified here.
- **C4** The binding fails if the account does not exist (a project where the Compute Engine API was never enabled has no
  default Compute account). Then set `cloud_build_service_account_email` to the account `gcloud builds get-default-service-account`
  shows, or `grant_cloud_build_roles = false`.
- **C5** The roles are in stage 1 so they exist before the image build (step 4). The retry loop around the build still treats every
  failure as transient; it does not yet stop early on this error.
- **C6** The `poc` environment also uses the platform module and now gets these grants by default.

## Design notes
- The only values substituted into SQL are the validated billing table name and fixed `group_by` expressions. Everything user-controlled (dates, limits, label key) is a query parameter.
- Citations show the billing table with the project ID masked.
- Dates are UTC; named periods end at yesterday (today is excluded as incomplete).

## Known limitations
- Billing export is not retroactive; history starts at enablement.
- Not tested against real BigQuery or a real Gemini call (no sandbox in Phase 2). The fake backend was removed on 2026-10-21; tests use Google-client doubles in `tests/fakes.py` injected through the `set_client()` seams.
- tflint and Docker unavailable on the dev machine; checks deferred to CI.
- `.env.example` could not be created in this session (write blocked by a permission rule); env vars are documented in README.
