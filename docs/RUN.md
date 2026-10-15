# Run guide

Placeholders only (`<...>`); never commit real project, org or billing IDs, and never create key files.

## What you get
| Feature | Where |
|---|---|
| Sign in, multiple users | `/accounts/login/`; staff manage users at `/admin/` |
| Connect a customer project | **Customer project** card, or `POST /api/onboard` |
| Recommendations (no LLM) | **Recommendations** card, or `GET /api/recommendations` |
| FinOps chat (Gemini agent) | **Ask about costs** card, or `POST /api/chat` |

## 1. Local demo (fake data, no cloud access for the data path)
```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
$env:DJANGO_DEBUG = "1"; $env:FINOPS_BACKEND = "fake"
$env:FINOPS_RECOMMENDER_LOCATIONS = "us-central1-a"   # the fake backend only returns data for this zone
$env:PYTHONPATH = "..\agent"
cd web
..\.venv\Scripts\python manage.py migrate
..\.venv\Scripts\python manage.py createsuperuser
..\.venv\Scripts\python manage.py runserver
```
Open http://127.0.0.1:8000 and sign in.
- **Recommendations** works with synthetic data (total 72.80 USD/month).
- **Chat** also needs Gemini access (Vertex AI or an API key per the ADK docs); without it chat returns "The agent failed to answer".

## 2. Add and manage users
1. Sign in at `/admin/` with the superuser.
2. Users -> Add user. Tick **Staff status** only for people who should reach `/admin/`.
3. To remove access, untick **Active**.

Default storage is ephemeral SQLite, so users are lost on restart. Set `DJANGO_DB_NAME` (+ `DJANGO_DB_USER`, `DJANGO_DB_PASSWORD`, `DJANGO_DB_HOST`) to use Postgres.

## 3. Real data (customer sandbox)
1. Follow `terraform/modules/customer_onboarding/README.md`: enable billing export first, apply the module, note the read-only SA email.
2. `gcloud auth application-default login` as a user with tokenCreator on that SA.
3. Set `FINOPS_BACKEND=bigquery`, `FINOPS_CUSTOMER_PROJECT_ID`, `FINOPS_CUSTOMER_SA_EMAIL`, `FINOPS_BILLING_TABLE`, `FINOPS_RECOMMENDER_LOCATIONS` (zones for VMs/disks, regions for IPs). See the README table.
4. Run the web app as in section 1 (without `FINOPS_BACKEND=fake`), sign in, click **Connect and test**.
5. Click **Load recommendations**, then ask in chat:
   - "Top 5 cost drivers last month?"
   - "Which projects grew the most week over week?"
   - "Show idle VMs, disks and IPs and estimated savings."
   - "List my GKE clusters" / "Find Cloud Run services labelled env=dev."

## 4. Deploy to your own Google Cloud
Full steps are in `docs/RUNBOOK.md` ("Deploy without local Docker (Cloud Build)"). In short:
1. `terraform/envs/poc`: set variables from `terraform.tfvars.example`, apply the secrets, Artifact Registry and IAM first (`-target`), load secret values, then apply the rest.
2. `gcloud builds submit --tag <REGION>-docker.pkg.dev/<PROJECT>/<REPO>/<SERVICE>:<TAG> .`
3. Set `platform_image` and apply again. The service is private (never public).
4. `gcloud run services proxy <SERVICE> --region <REGION> --project <PROJECT>`, browse http://localhost:8080 and sign in as the bootstrap superuser.
5. Onboard each customer with the module in `terraform/modules/customer_onboarding`.

## 5. Checks before you commit
```powershell
.venv\Scripts\ruff check .; .venv\Scripts\ruff format --check .; .venv\Scripts\mypy; .venv\Scripts\python -m pytest
terraform fmt -check -recursive terraform
```

## Known limits
- Billing export is not retroactive; history starts when you enable it.
- Savings are the Recommender API's own 30-day projections; blank means the API gave none.
- Resource lookup covers 10 asset types (Compute, Storage, BigQuery, Cloud SQL, GKE, Cloud Run, Cloud Functions); the new GKE/Run/Functions types are unverified live (see VERIFY V14b).
- Idle detection covers VMs, disks and IPs only. Only GCP is supported.
- Open items are tracked in `docs/ASSUMPTIONS.md`.
