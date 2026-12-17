# FinOps Helper (PoC)

A FinOps dashboard and AI chat for GCP: cost (BigQuery Billing Export), a full resource inventory (Cloud Asset Inventory), resource metrics (Cloud Monitoring) and recommendations (Recommender API). The chat is a small multi-agent team: a coordinator routes each question to a cost analyst, resource analyst or optimization advisor. Read-only, impersonation-based, fixed parameterized SQL (the LLM never writes SQL). Every number comes from a real Google API; there is no demo or fake mode.

## Local dev (Phase 2)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest; .venv\Scripts\ruff check .; .venv\Scripts\mypy
```

### Run the agent in the ADK dev UI

Set the `FINOPS_CUSTOMER_*` variables below, then:

```powershell
.venv\Scripts\adk web agent      # opens the ADK dev UI; needs Gemini access configured per ADK docs
```

### Environment variables (ADK dev UI only; the web app takes these from the Connection tab)

Environment variables (placeholders; never commit real values):

| Variable | Meaning |
|---|---|
| `FINOPS_CUSTOMER_PROJECT_ID` | `<CUSTOMER_PROJECT_ID>`, runs the query jobs |
| `FINOPS_CUSTOMER_SA_EMAIL` | read-only SA created by `terraform/modules/customer_onboarding` |
| `FINOPS_BILLING_TABLE` | `<project>.<dataset>.<table>` of the standard usage cost export |
| `FINOPS_MAX_BYTES_BILLED` | per-query cap, default 5 GiB |
| `FINOPS_MODEL` | Gemini model id |
| `FINOPS_REQUIRED_LABELS` | Optional. Rule checks: comma-separated label keys every resource should carry (max 5), default `environment,owner,cost-center` |
| `FINOPS_UTIL_DAYS`, `FINOPS_IDLE_AVG_CPU`, `FINOPS_IDLE_PEAK_CPU` | Optional. Rule checks: days of CPU history (1 to 14, default 14); idle if average below 0.05 and peak below 0.20 (fractions of 1.0) |
| `FINOPS_CONCENTRATION_PCT`, `FINOPS_CREDITS_PCT`, `FINOPS_ANOMALY_SCORE` | Optional. Rule checks: one service's share of net spend (default 60), credits as a share of gross spend (default 20) and how many robust standard deviations above its typical day a daily cost must be to count as an anomaly (default 4); not approved Valtech values (ASSUMPTIONS R1) |
| (Rule settings) | Administrators can override these rule thresholds per project on the Connection tab; saved values beat the `FINOPS_*` variables above (ASSUMPTIONS R10) |
| `FINOPS_NOTIFY_WEBHOOK_URL`, `FINOPS_NOTIFY_ALLOWED_HOSTS` | Optional, for `python web/manage.py notify_findings --send`. The webhook URL is a secret (use Secret Manager); nothing is sent unless it is set and its host matches the comma-separated allowed domains. Dry run without `--send`. Not security reviewed (ASSUMPTIONS N1). A schedule for it exists in Terraform (`notify_schedule`, off by default; `docs/DEPLOY_AND_RUN.md` 5.1) |
| `FINOPS_NOTIFY_MIN_SEVERITY`, `FINOPS_NOTIFY_INCLUDE_TITLES`, `FINOPS_APP_URL` | Optional. Lowest severity to report (default `medium`); `1` adds finding titles, which name resources, to the message (default: counts and rule IDs only); https link to the app shown in the message |
| `FINOPS_HISTORY_MIN_MINUTES` | Optional. Minimum minutes between stored dashboard check runs for the history, default `60` (0 stores every full run). Scheduled runs are always stored |
| `FINOPS_REPORT_RATE` | Optional. Rate limit of the executive summary download, default `4/min` |
| `FINOPS_UNLABELED_SPEND_PCT`, `FINOPS_SPIKE_PCT`, `FINOPS_MIN_AMOUNT` | Optional. Rule checks: unlabeled-spend share (default 20), week-over-week increase (default 30), and minimum amount in billing currency before anything is flagged (default 50). Defaults are not approved Valtech values (ASSUMPTIONS R1) |
| `FINOPS_CHECKS_RATE` | Optional. Per-user rate limit for the dashboard Checks tab, default `6/min` (each run makes several billing, inventory and monitoring calls) |
| `FINOPS_RECOMMENDER_LOCATIONS` | Optional. Comma-separated zones to query for recommendations, e.g. `europe-west1-b,europe-west1-c` (no spaces; IP regions are derived). Empty = discovered from the project's VMs, disks and addresses |

Locally, run `gcloud auth application-default login` as a user granted tokenCreator on the read-only SA. No key files.

### Run the web app locally

```powershell
$env:DJANGO_DEBUG = "1"
cd web
..\.venv\Scripts\python manage.py migrate
..\.venv\Scripts\python manage.py createsuperuser   # local user for the login page
$env:PYTHONPATH = "..\agent"; ..\.venv\Scripts\python manage.py runserver
```
Open http://127.0.0.1:8000, sign in, open the **Connection** tab and connect a project (needs `gcloud auth application-default login` as a user with tokenCreator on the read-only SA), then use the Overview, Recommendations, Resources, Metrics and Ask AI tabs. The chat needs Gemini access (ADK docs); `POST /api/onboard` and `POST /api/chat` require login and the CSRF token. With `docker compose up --build` (needs `DEV_PASSWORD` in your shell) the same app runs on :8080.

On macOS or Linux the same thing is one command: `scripts/run.sh local` (creates `.venv`, installs, migrates, offers to create the first user, starts the dev server on :8000; needs Python 3.12). `scripts/run.sh check` runs all the project checks.

### API
- `POST /api/onboard` `{project_id, sa_email, billing_table}`: impersonates the SA and runs a dry-run query; stores nothing secret.
- `POST /api/chat` `{message}` (max 1000 chars): returns `{answer, sources[]}`.
- `GET /api/dashboard/spend?period=&group_by=&n=`, `GET /api/dashboard/trend?window=&group_by=`, `GET /api/dashboard/resources?asset_type=&limit=&label_key=&label_value=`: dashboard data from the same fixed-SQL billing tools and Asset Inventory (no LLM call). Throttle `FINOPS_DASHBOARD_RATE` (default 60/min). Spend and trend totals cover only the rows returned (`truncated` says when more groups exist).
- `GET /api/dashboard/inventory?limit=` (all resources, any type, up to 500, with counts per type) and `GET /api/dashboard/metrics?metric=&days=&limit=` (`vm_cpu`, `cloudsql_cpu`, `bucket_size` from Cloud Monitoring; average of daily means and highest daily maximum).
- `GET /api/recommendations`: idle VMs/disks/IPs plus rightsizing straight from the Recommender API (no LLM call); returns per-currency savings totals, partial errors and sources. Throttle `FINOPS_RECOMMENDATIONS_RATE` (default 10/min).
- Deploy: `terraform/modules/platform` (Cloud Run, Artifact Registry, platform SA); image push is automated in Phase 5.

## Set up in your own cloud
One script deploys everything into a single GCP project: `scripts/deploy.ps1` (PowerShell, dry run with `-PlanOnly`) or `scripts/deploy.sh` (bash on macOS, Linux, WSL and Cloud Shell, same stages, dry run with `--plan-only`; options are kebab-case, see `--help`). `scripts/run.sh` covers day to day: `local` (run the web app), `check` (ruff, mypy, pytest, terraform fmt), `proxy`, `logs` and `notify`. Deploy, run, update and remove it with `docs/DEPLOY_AND_RUN.md`.

## CI/CD
- `ci.yml` (PRs and main): ruff, mypy, pytest, `terraform fmt/validate`, tflint, Docker build (no push), gitleaks over full history.
- `publish-image.yml` (main): pushes to Artifact Registry via Workload Identity Federation (repo variables `WIF_PROVIDER`, `WIF_SERVICE_ACCOUNT`, `AR_REPOSITORY`; no keys or secrets). Pull requests can never push. All actions are pinned to commit SHAs. Enable it with the platform module variables `enable_github_wif` and `github_repository`.

## Demo script (sandbox project)
1. Follow `terraform/modules/customer_onboarding/README.md`: enable billing export to a sandbox dataset, apply the module, note the read-only SA email.
2. Run the web app (above) and sign in. Recommender locations are discovered from your resources unless you set `FINOPS_RECOMMENDER_LOCATIONS`.
3. In the **Connection** tab enter the project ID, read-only SA email and export table, then **Connect and test** (or `POST /api/onboard`): expect "Impersonation and dry-run query succeeded".
4. Ask each question and check that the answer ends with a Source (data source + time range):
   - "Top 5 cost drivers last month?"
   - "Which projects grew the most week over week?"
   - "Show idle VMs/disks/IPs and estimated savings."
5. Inspect the `finops.audit` log lines: tool, masked params, row count, bytes billed, latency.
Live results of the inventory and metrics tools have not been verified against a real project yet; see `docs/ASSUMPTIONS.md` (V23, V24).

## Layout
See `terraform/modules/customer_onboarding/README.md` for the onboarding checklist and `docs/ASSUMPTIONS.md` for VERIFY items.
