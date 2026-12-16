#!/usr/bin/env bash
# Sets up the whole FinOps Helper in ONE existing GCP project (billing dataset, platform, read-only identity).
# Bash port of scripts/deploy.ps1 (macOS, Linux, WSL, Cloud Shell). Same stages, same behaviour.
#
# Stages (re-runnable; each step skips work that is already done):
#   1. preflight checks and bootstrap APIs
#   2. terraform stage 1 (APIs, platform SA, Artifact Registry, empty secrets)
#   3. generate and load the two secrets (values are never printed or written to Terraform state)
#   4. build the image with Cloud Build
#   5. terraform stage 2 (Cloud Run, read-only SA, impersonation, billing dataset)
# Enabling Cloud Billing export itself is NOT possible from here; the script prints that last manual step.
# No service account keys are created. Use --plan-only first for a dry run (no changes).
#
# Needs: bash 3.2+, gcloud, terraform, curl, openssl.

set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/deploy.sh --project-id <PROJECT_ID> [options]

  --project-id ID                  (required) the GCP project to deploy into
  --region REGION                  default europe-west1
  --billing-account-id ID          billing account to link (optional)
  --billing-export-dataset NAME    default billing_export
  --billing-export-location LOC    default EU
  --use-existing-billing-dataset   the dataset already exists; do not create it
  --detailed-export                use the detailed usage cost export
  --allow-public-access            public Cloud Run URL protected by the app login (default: private, use the proxy)
  --billing-export-table NAME      table name when it is not the standard one
  --billing-export-project ID      export dataset lives in another project
  --model ID                       Gemini model id
  --recommender-role ROLE          extra read-only recommender viewer role (repeatable)
  --max-bytes-billed-gib N         per-query BigQuery cap, 1 to 1024
  --partition-mode MODE            ingestion | usage_start_time
  --vertex-location REGION         Vertex AI location
  --recommender-locations LIST     comma-separated zones/regions, no spaces (default: discovered)
  --invoker-member MEMBER          who may open the app, e.g. user:you@example.com (repeatable)
  --skip-cloud-build-roles         do not grant the Cloud Build account its build roles (you manage them)
  --cloud-build-service-account E  account builds run as (default: the project's default Compute Engine account)
  --image-tag TAG                  default v<yyyymmddHHMM>
  --plan-only                      dry run: terraform plan, no changes
  --skip-build                     skip the Cloud Build step (the image must already exist)
  --auto-approve                   do not ask before terraform apply
  --parallelism N                  concurrent Google API calls in Terraform (0 = default 10); try 3 on a flaky network
  -h, --help                       this text
EOF
}

# ------------------------------------------------------------------ settings (set by parse_args)
PROJECT_ID=""
REGION="europe-west1"
BILLING_ACCOUNT_ID=""
BILLING_EXPORT_DATASET="billing_export"
BILLING_EXPORT_LOCATION="EU"
USE_EXISTING_BILLING_DATASET=0
DETAILED_EXPORT=0
ALLOW_PUBLIC_ACCESS=0
BILLING_EXPORT_TABLE=""
BILLING_EXPORT_PROJECT=""
MODEL=""
RECOMMENDER_ROLES=()
MAX_BYTES_BILLED_GIB=0
PARTITION_MODE=""
VERTEX_LOCATION=""
RECOMMENDER_LOCATIONS=""
INVOKER_MEMBERS=()
IMAGE_TAG=""
SKIP_CLOUD_BUILD_ROLES=0
CLOUD_BUILD_SERVICE_ACCOUNT=""
PLAN_ONLY=0
SKIP_BUILD=0
AUTO_APPROVE=0
PARALLELISM=0

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
TF_DIR="$REPO_ROOT/terraform/envs/single_project"
SERVICE_NAME="finops-helper" # defaults of modules/platform (service_name, repository_id)
SECRET_IDS=("$SERVICE_NAME-django-secret-key" "$SERVICE_NAME-admin-password")

# ------------------------------------------------------------------ helpers
step() { printf '\n\033[36m== %s\033[0m\n' "$1"; }
note() { printf '  %s\n' "$1"; }
warn() { printf 'WARNING: %s\n' "$1" >&2; }
die() { printf 'ERROR: %s\n' "$1" >&2; exit 1; }

need_arg() { [[ $# -ge 2 && -n "${2:-}" ]] || die "$1 needs a value (see --help)."; }

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --project-id) need_arg "$@"; PROJECT_ID="$2"; shift 2 ;;
      --region) need_arg "$@"; REGION="$2"; shift 2 ;;
      --billing-account-id) need_arg "$@"; BILLING_ACCOUNT_ID="$2"; shift 2 ;;
      --billing-export-dataset) need_arg "$@"; BILLING_EXPORT_DATASET="$2"; shift 2 ;;
      --billing-export-location) need_arg "$@"; BILLING_EXPORT_LOCATION="$2"; shift 2 ;;
      --use-existing-billing-dataset) USE_EXISTING_BILLING_DATASET=1; shift ;;
      --detailed-export) DETAILED_EXPORT=1; shift ;;
      --allow-public-access) ALLOW_PUBLIC_ACCESS=1; shift ;;
      --billing-export-table) need_arg "$@"; BILLING_EXPORT_TABLE="$2"; shift 2 ;;
      --billing-export-project) need_arg "$@"; BILLING_EXPORT_PROJECT="$2"; shift 2 ;;
      --model) need_arg "$@"; MODEL="$2"; shift 2 ;;
      --recommender-role) need_arg "$@"; RECOMMENDER_ROLES+=("$2"); shift 2 ;;
      --max-bytes-billed-gib) need_arg "$@"; MAX_BYTES_BILLED_GIB="$2"; shift 2 ;;
      --partition-mode) need_arg "$@"; PARTITION_MODE="$2"; shift 2 ;;
      --vertex-location) need_arg "$@"; VERTEX_LOCATION="$2"; shift 2 ;;
      --recommender-locations) need_arg "$@"; RECOMMENDER_LOCATIONS="$2"; shift 2 ;;
      --invoker-member) need_arg "$@"; INVOKER_MEMBERS+=("$2"); shift 2 ;;
      --image-tag) need_arg "$@"; IMAGE_TAG="$2"; shift 2 ;;
      --skip-cloud-build-roles) SKIP_CLOUD_BUILD_ROLES=1; shift ;;
      --cloud-build-service-account) need_arg "$@"; CLOUD_BUILD_SERVICE_ACCOUNT="$2"; shift 2 ;;
      --plan-only) PLAN_ONLY=1; shift ;;
      --skip-build) SKIP_BUILD=1; shift ;;
      --auto-approve) AUTO_APPROVE=1; shift ;;
      --parallelism) need_arg "$@"; PARALLELISM="$2"; shift 2 ;;
      -h | --help) usage; exit 0 ;;
      *) usage >&2; die "Unknown option: $1" ;;
    esac
  done
  [[ -n "$PROJECT_ID" ]] || { usage >&2; die "--project-id is required."; }
  [[ "$PROJECT_ID" =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]] || die "--project-id '$PROJECT_ID' is not a valid GCP project ID."
  [[ "$MAX_BYTES_BILLED_GIB" =~ ^[0-9]+$ && "$MAX_BYTES_BILLED_GIB" -le 1024 ]] || die "--max-bytes-billed-gib must be 0 to 1024."
  [[ "$PARALLELISM" =~ ^[0-9]+$ && "$PARALLELISM" -le 32 ]] || die "--parallelism must be 0 to 32."
  case "$PARTITION_MODE" in "" | ingestion | usage_start_time) ;; *) die "--partition-mode must be ingestion or usage_start_time." ;; esac
}

assert_tool() { command -v "$1" >/dev/null 2>&1 || die "'$1' was not found on PATH. Install it and re-run."; }

# 48 random bytes, URL-safe base64 without padding. Never printed.
new_random_secret() { openssl rand -base64 48 | tr -d '\n=' | tr '+/' '-_'; }

# Adds a generated value only when the secret has no enabled version yet. The value goes to gcloud on stdin:
# no temp file, no trailing newline, never printed.
add_secret_version_if_missing() {
  local id="$1" existing
  existing="$(gcloud secrets versions list "$id" --project "$PROJECT_ID" --filter="state=ENABLED" --format="value(name)" --limit=1)" \
    || die "Listing versions of secret $id failed."
  if [[ -n "$existing" ]]; then
    note "$id already has a value; leaving it unchanged."
    return 0
  fi
  new_random_secret | gcloud secrets versions add "$id" --project "$PROJECT_ID" --data-file=- >/dev/null \
    || die "Adding a version to secret $id failed."
  note "$id: value generated and stored."
}

# Network trouble talking to Google, as Terraform words it. Re-running is safe: plan changes nothing and apply is idempotent.
TRANSIENT_ERROR_PATTERN='context deadline exceeded|i/o timeout|TLS handshake timeout|connection reset by peer|unexpected EOF|Client\.Timeout exceeded|temporarily unavailable|502 Bad Gateway|503 Service Unavailable'

# terraform <args...>; with RETRY=1 the output is captured to recognise network timeouts and it tries up to 3 times.
# Use RETRY=1 only for runs that never ask a question: capturing output would hide Terraform's prompt.
run_terraform() {
  local attempts=1 i log rc
  if [[ "${RETRY:-0}" == 1 ]]; then attempts=3; fi
  for ((i = 1; i <= attempts; i++)); do
    if [[ "${RETRY:-0}" != 1 ]]; then
      terraform "-chdir=$TF_DIR" "$@" || die "terraform $1 failed."
      return 0
    fi
    log="$(mktemp)"
    set +e # a failing terraform must not end the script before the output is inspected
    terraform "-chdir=$TF_DIR" "$@" 2>&1 | tee "$log"
    rc="${PIPESTATUS[0]}"
    set -e
    if [[ "$rc" -eq 0 ]]; then rm -f "$log"; return 0; fi
    if [[ "$i" -lt "$attempts" ]] && grep -Eq "$TRANSIENT_ERROR_PATTERN" "$log"; then
      rm -f "$log"
      warn "Network timeout talking to Google (attempt $i of $attempts). Retrying in 20 seconds; nothing was changed by the failed run."
      sleep 20
      continue
    fi
    rm -f "$log"
    die "terraform $1 failed (exit code $rc)."
  done
}

parallelism_args() { if [[ "$PARALLELISM" -gt 0 ]]; then printf '%s\n' "-parallelism=$PARALLELISM"; fi; }

# Terraform and gcloud both call Google APIs over HTTPS. If these do not answer quickly, say so up front.
# A warning only: Terraform may use a proxy this check does not.
test_google_api_reachable() {
  local slow=8 host seconds code
  for host in cloudresourcemanager.googleapis.com serviceusage.googleapis.com iam.googleapis.com; do
    code=0
    seconds="$(curl -s -o /dev/null -m 15 -w '%{time_total}' "https://$host/" 2>/dev/null)" || code=$?
    if [[ "$code" -ne 0 ]]; then
      warn "$host did not answer within 15 s. Terraform will probably time out. Check VPN, proxy (HTTPS_PROXY) and firewall; try --parallelism 3."
    elif awk -v s="$seconds" -v t="$slow" 'BEGIN { exit !(s >= t) }'; then
      warn "$host answered slowly ($seconds s). If Terraform times out, re-run with --parallelism 3."
    else
      note "Network: $host reachable ($seconds s)"
    fi
  done
  if [[ -n "${HTTPS_PROXY:-}${HTTP_PROXY:-}${https_proxy:-}${http_proxy:-}" ]]; then
    note "A proxy is set in the environment; Terraform uses it for Google API calls."
  fi
}

default_invoker() {
  local account kind
  account="$(gcloud config get-value account 2>/dev/null || true)"
  [[ -n "$account" ]] || return 0
  kind="user"
  if [[ "$account" == *.gserviceaccount.com ]]; then kind="serviceAccount"; fi
  printf '%s:%s\n' "$kind" "$account"
}

# Permissions the deployment needs on the project (documented IAM permission names). The Owner role covers all of them.
REQUIRED_PERMISSIONS=(
  serviceusage.services.get serviceusage.services.list serviceusage.services.enable
  iam.serviceAccounts.create resourcemanager.projects.setIamPolicy
  run.services.create secretmanager.secrets.create artifactregistry.repositories.create
  bigquery.datasets.create cloudbuild.builds.create
)

# Prints the permissions the token does NOT hold on the project, one per line. Returns 2 when it cannot be checked.
missing_permissions() {
  local token="$1" body response perm
  body="$(printf '"%s",' "${REQUIRED_PERMISSIONS[@]}")"
  body="{\"permissions\":[${body%,}]}"
  response="$(curl -s -m 30 -X POST \
    -H "Authorization: Bearer $token" -H "x-goog-user-project: $PROJECT_ID" -H "Content-Type: application/json" \
    -d "$body" "https://cloudresourcemanager.googleapis.com/v1/projects/${PROJECT_ID}:testIamPermissions")" || return 2
  case "$response" in *'"error"'*) return 2 ;; esac
  for perm in "${REQUIRED_PERMISSIONS[@]}"; do
    printf '%s' "$response" | grep -q "\"$perm\"" || printf '%s\n' "$perm"
  done
}

# Terraform authenticates with application default credentials, which can be a different account from `gcloud auth login`.
# Check THAT identity up front: otherwise `terraform plan` fails later with 403 "The caller does not have permission".
assert_deploy_permissions() {
  local gcloud_account="$1" token email who missing rc
  token="$(gcloud auth application-default print-access-token 2>/dev/null)" || token=""
  [[ -n "$token" ]] || die "No application default credentials. Run 'gcloud auth application-default login'."
  email="$(curl -s -m 15 -X POST -d "access_token=$token" https://oauth2.googleapis.com/tokeninfo 2>/dev/null |
    sed -n 's/.*"email": *"\([^"]*\)".*/\1/p' | head -n 1)" || email=""
  who="${email:-unknown account}"
  note "gcloud account:                   $gcloud_account"
  note "Terraform identity (ADC):         $who"
  if [[ -n "$email" && -n "$gcloud_account" && "$email" != "$gcloud_account" ]]; then
    warn "gcloud and application default credentials are DIFFERENT accounts. Terraform uses the second. If that is not the project owner, run 'gcloud auth application-default login' as the owner."
  fi
  if [[ -n "${GOOGLE_APPLICATION_CREDENTIALS:-}" || -n "${GOOGLE_IMPERSONATE_SERVICE_ACCOUNT:-}" ]]; then
    warn "GOOGLE_APPLICATION_CREDENTIALS or GOOGLE_IMPERSONATE_SERVICE_ACCOUNT is set; Terraform will use that identity instead."
  fi
  rc=0
  missing="$(missing_permissions "$token")" || rc=$?
  if [[ "$rc" -ne 0 ]]; then
    warn "Could not check this identity's permissions on $PROJECT_ID; continuing."
    return 0
  fi
  if [[ -n "$missing" ]]; then
    die "The identity Terraform uses ($who) is missing permissions on project ${PROJECT_ID}: $(printf '%s' "$missing" | tr '\n' ' ')
That is why terraform fails with 403 'The caller does not have permission'. Fix one of:
  1. Sign in as the project owner: gcloud auth application-default login (and gcloud auth login).
  2. Have an owner grant this identity access (Owner covers everything; narrower roles need all of the permissions above):
       gcloud projects add-iam-policy-binding $PROJECT_ID --member=user:$who --role=roles/owner"
  fi
  note "Permissions on ${PROJECT_ID}: OK for $who"
}

# When the deploy is told NOT to create the billing export dataset it must already exist with exactly this name,
# otherwise Terraform fails late (404 while granting read access). Check first and say which datasets do exist.
assert_billing_dataset_exists() {
  local export_project="$1" dataset="$2" token base code found seen
  token="$(gcloud auth application-default print-access-token 2>/dev/null)" || return 0
  [[ -n "$token" ]] || return 0
  base="https://bigquery.googleapis.com/bigquery/v2/projects/$export_project/datasets"
  code="$(curl -s -o /dev/null -m 30 -w '%{http_code}' -H "Authorization: Bearer $token" -H "x-goog-user-project: $PROJECT_ID" "$base/$dataset")" || code="000"
  if [[ "$code" == 200 ]]; then
    note "Billing export dataset ${export_project}:${dataset}: found"
    return 0
  fi
  if [[ "$code" != 404 ]]; then
    warn "Could not check that dataset ${export_project}:${dataset} exists (HTTP $code); continuing."
    return 0
  fi
  found="$(curl -s -m 30 -H "Authorization: Bearer $token" -H "x-goog-user-project: $PROJECT_ID" "${base}?maxResults=50" 2>/dev/null |
    sed -n 's/.*"datasetId": *"\([^"]*\)".*/\1/p' | paste -sd, - | sed 's/,/, /g')" || found=""
  if [[ -n "$found" ]]; then seen="Datasets in ${export_project}: $found."; else seen="No datasets in ${export_project} were visible to you."; fi
  die "Billing export dataset '${export_project}:${dataset}' does not exist, but this deploy was told not to create it
(--use-existing-billing-dataset or --billing-export-project). $seen
Fix one of:
  1. Name the real one: --billing-export-dataset <name>  (add --billing-export-project <project> if it is in another project).
  2. No export dataset yet: remove --use-existing-billing-dataset so Terraform creates '${dataset}', then switch on billing export in Cloud Console."
}

# Terraform gives variable files priority over the TF_VAR_* values this script sets, so a terraform.tfvars in the env folder
# silently wins over every option you pass (old project, dataset, model, even the container image). Refuse to run with one.
assert_no_tfvars_override() {
  local files=() f names
  for f in "$TF_DIR"/terraform.tfvars "$TF_DIR"/terraform.tfvars.json "$TF_DIR"/*.auto.tfvars "$TF_DIR"/*.auto.tfvars.json; do
    if [[ -f "$f" ]]; then files+=("$f"); fi
  done
  [[ ${#files[@]} -gt 0 ]] || return 0
  names="$(grep -hEo '^[[:space:]]*[A-Za-z_][A-Za-z0-9_]*[[:space:]]*=' "${files[@]}" 2>/dev/null | tr -d ' \t=' | sort -u | paste -sd, - | sed 's/,/, /g')" || names=""
  die "Found $(printf '%s ' "${files[@]##*/}")in $TF_DIR.${names:+ It sets: $names.}
Terraform applies variable files OVER the options you pass to this script, so values in it (for example an old project, dataset, model or the placeholder container image) would silently win. Move it out of the way and use the script options instead:
  mv '${files[0]}' '${files[0]}.disabled'"
}

# Zones (europe-west1-b) or regions (europe-west1), comma-separated, no spaces. Anything else would be sent to Google as a location.
assert_locations_format() {
  [[ -n "$1" ]] || return 0
  if ! printf '%s' "$1" | LC_ALL=C grep -Eq '^[a-z]+-[a-z]+[0-9](-[a-z])?(,[a-z]+-[a-z]+[0-9](-[a-z])?)*$'; then
    die "--recommender-locations '$1' is not a list of GCP zones or regions. Use comma-separated zones such as europe-west1-b,europe-west1-c (no spaces), or leave it out: the locations are then discovered from your VMs, disks and addresses."
  fi
}

# Terraform keeps what it created in a state file. One state per PROJECT (a workspace named after it) stops a deploy to
# project B from refreshing, replacing or destroying the resources recorded for project A.
select_project_workspace() {
  local listing
  listing="$(terraform "-chdir=$TF_DIR" workspace list)" || die "terraform workspace list failed."
  if printf '%s\n' "$listing" | sed 's/^[* ]*//; s/[[:space:]]*$//' | grep -Fxq "$PROJECT_ID"; then
    run_terraform workspace select "$PROJECT_ID"
  else
    run_terraform workspace new "$PROJECT_ID"
  fi
  note "Terraform state (workspace): $PROJECT_ID"
}

# JSON array of strings from the arguments. Callers validate the values first, so no escaping is needed.
json_array() {
  local out="" item
  for item in "$@"; do out+="\"$item\","; done
  printf '[%s]' "${out%,}"
}

main() {
  parse_args "$@"
  local approve=() par=() image account billing roles stage1 t out

  # -------------------------------------------------------------- 1. preflight
  step "1/5 Preflight"
  assert_tool gcloud
  assert_tool terraform
  assert_tool curl
  assert_tool openssl
  assert_no_tfvars_override
  assert_locations_format "$RECOMMENDER_LOCATIONS"
  test_google_api_reachable
  account="$(gcloud config get-value account 2>/dev/null || true)"
  [[ -n "$account" ]] || die "No gcloud account. Run 'gcloud auth login' and 'gcloud auth application-default login'."
  assert_deploy_permissions "$account"
  if [[ "$USE_EXISTING_BILLING_DATASET" == 1 || -n "$BILLING_EXPORT_PROJECT" ]]; then
    assert_billing_dataset_exists "${BILLING_EXPORT_PROJECT:-$PROJECT_ID}" "$BILLING_EXPORT_DATASET"
  fi
  gcloud projects describe "$PROJECT_ID" --format="value(projectId)" >/dev/null \
    || die "Reading project $PROJECT_ID failed (does it exist and can you see it?)."
  billing="$(gcloud billing projects describe "$PROJECT_ID" --format="value(billingEnabled)" 2>/dev/null || true)"
  [[ "$billing" == "True" ]] || warn "Could not confirm billing is enabled on $PROJECT_ID. Link a billing account first if the next steps fail."
  if [[ ${#INVOKER_MEMBERS[@]} -eq 0 ]]; then
    while IFS= read -r t; do if [[ -n "$t" ]]; then INVOKER_MEMBERS+=("$t"); fi; done < <(default_invoker)
    if [[ ${#INVOKER_MEMBERS[@]} -gt 0 ]]; then
      note "No --invoker-member given; only ${INVOKER_MEMBERS[*]} will be able to open the app."
    fi
  fi
  for t in ${INVOKER_MEMBERS[@]+"${INVOKER_MEMBERS[@]}"}; do
    [[ "$t" =~ ^(user|serviceAccount|group|domain):[A-Za-z0-9._%+@-]+$ ]] || die "--invoker-member '$t' must look like user:you@example.com."
  done
  [[ -n "$IMAGE_TAG" ]] || IMAGE_TAG="v$(date +%Y%m%d%H%M)"
  image="$REGION-docker.pkg.dev/$PROJECT_ID/$SERVICE_NAME/$SERVICE_NAME:$IMAGE_TAG"

  # Terraform input through process environment variables: nothing is written to disk.
  export TF_VAR_project_id="$PROJECT_ID"
  export TF_VAR_region="$REGION"
  export TF_VAR_billing_export_dataset_id="$BILLING_EXPORT_DATASET"
  export TF_VAR_billing_export_location="$BILLING_EXPORT_LOCATION"
  export TF_VAR_recommender_locations="$RECOMMENDER_LOCATIONS"
  export TF_VAR_invoker_members
  TF_VAR_invoker_members="$(json_array ${INVOKER_MEMBERS[@]+"${INVOKER_MEMBERS[@]}"})"
  [[ -z "$BILLING_ACCOUNT_ID" ]] || export TF_VAR_billing_account_id="$BILLING_ACCOUNT_ID"
  [[ "$USE_EXISTING_BILLING_DATASET" != 1 ]] || export TF_VAR_create_billing_dataset="false"
  [[ -z "$BILLING_EXPORT_TABLE" ]] || export TF_VAR_billing_export_table="$BILLING_EXPORT_TABLE"
  [[ -z "$BILLING_EXPORT_PROJECT" ]] || export TF_VAR_billing_export_project_id="$BILLING_EXPORT_PROJECT"
  [[ "$DETAILED_EXPORT" != 1 ]] || export TF_VAR_billing_export_kind="detailed"
  if [[ "$ALLOW_PUBLIC_ACCESS" == 1 ]]; then
    export TF_VAR_allow_public_access="true"
    warn "--allow-public-access: anyone on the internet can reach the app URL; the app login (roles, lockout) is the only gate. Use strong passwords. Re-running without this switch makes the app private again."
  fi
  [[ -z "$MODEL" ]] || export TF_VAR_model="$MODEL"
  if [[ ${#RECOMMENDER_ROLES[@]} -gt 0 ]]; then
    # The compute role stays: the four Compute recommenders need it.
    roles="$( (echo roles/recommender.computeViewer; printf '%s\n' "${RECOMMENDER_ROLES[@]}") | sed 's/^[[:space:]]*//; s/[[:space:]]*$//' | grep -v '^$' | sort -u)"
    while IFS= read -r t; do
      [[ "$t" =~ ^roles/recommender\.([A-Za-z]*Viewer|viewer)$ ]] \
        || die "--recommender-role: '$t' is not a read-only recommender viewer role (roles/recommender.<name>Viewer or roles/recommender.viewer)."
    done <<<"$roles"
    # shellcheck disable=SC2046
    export TF_VAR_recommender_roles
    TF_VAR_recommender_roles="$(json_array $roles)"
  fi
  [[ "$MAX_BYTES_BILLED_GIB" -le 0 ]] || export TF_VAR_max_bytes_billed_gib="$MAX_BYTES_BILLED_GIB"
  [[ -z "$PARTITION_MODE" ]] || export TF_VAR_partition_mode="$PARTITION_MODE"
  [[ -z "$VERTEX_LOCATION" ]] || export TF_VAR_vertex_ai_location="$VERTEX_LOCATION"
  [[ "$SKIP_CLOUD_BUILD_ROLES" != 1 ]] || export TF_VAR_grant_cloud_build_roles="false"
  [[ -z "$CLOUD_BUILD_SERVICE_ACCOUNT" ]] || export TF_VAR_cloud_build_service_account_email="$CLOUD_BUILD_SERVICE_ACCOUNT"

  note "Project: $PROJECT_ID  Region: $REGION  Terraform: $TF_DIR"
  step "Bootstrap APIs"
  gcloud services enable serviceusage.googleapis.com cloudresourcemanager.googleapis.com --project "$PROJECT_ID" \
    || die "Enabling bootstrap APIs failed."
  RETRY=1 run_terraform init -input=false
  select_project_workspace

  while IFS= read -r t; do if [[ -n "$t" ]]; then par+=("$t"); fi; done < <(parallelism_args)

  if [[ "$PLAN_ONLY" == 1 ]]; then
    step "Plan only (no changes are made)"
    RETRY=1 run_terraform plan -input=false ${par[@]+"${par[@]}"}
    printf '\nDry run finished. Re-run without --plan-only to deploy.\n'
    return 0
  fi

  [[ "$AUTO_APPROVE" != 1 ]] || approve=(-auto-approve)
  local retry_apply=0
  [[ "$AUTO_APPROVE" != 1 ]] || retry_apply=1

  # -------------------------------------------------------------- 2. terraform stage 1
  step "2/5 Terraform stage 1: APIs, platform service account, registry, empty secrets, build roles"
  stage1=(
    -target=module.platform.google_project_service.required
    -target=module.platform.google_service_account.platform
    -target=module.platform.google_artifact_registry_repository.images
    -target=module.platform.google_secret_manager_secret.django_secret_key
    -target=module.platform.google_secret_manager_secret.admin_password
    # the roles the image build needs; they must exist before step 4 (a build without them fails with 403)
    -target=module.platform.google_project_iam_member.build_source_reader
    -target=module.platform.google_project_iam_member.build_log_writer
    -target=module.platform.google_artifact_registry_repository_iam_member.build_image_writer
  )
  RETRY=$retry_apply run_terraform apply -input=false ${par[@]+"${par[@]}"} "${stage1[@]}" ${approve[@]+"${approve[@]}"}

  # -------------------------------------------------------------- 3. secrets
  step "3/5 Secrets (generated here, never printed)"
  for t in "${SECRET_IDS[@]}"; do add_secret_version_if_missing "$t"; done

  # -------------------------------------------------------------- 4. image
  if [[ "$SKIP_BUILD" == 1 ]]; then
    step "4/5 Build skipped (--skip-build); expecting $image to exist"
  else
    step "4/5 Build image with Cloud Build: $image"
    local built=0 attempt
    for attempt in 1 2 3; do
      if gcloud builds submit --tag "$image" --project "$PROJECT_ID" "$REPO_ROOT"; then built=1; break; fi
      warn "Build attempt $attempt failed (a PERMISSION_DENIED right after enabling the API often passes on retry)."
      sleep 20
    done
    [[ "$built" == 1 ]] || die "Image build failed 3 times. Check Cloud Build permissions for this project."
  fi

  # -------------------------------------------------------------- 5. terraform stage 2
  step "5/5 Terraform stage 2: Cloud Run, read-only identity, billing dataset"
  export TF_VAR_platform_image="$image"
  RETRY=$retry_apply run_terraform apply -input=false ${par[@]+"${par[@]}"} ${approve[@]+"${approve[@]}"}

  # -------------------------------------------------------------- summary
  tf_out() { terraform "-chdir=$TF_DIR" output -raw "$1" 2>/dev/null || true; }
  printf '\n\033[32mDone. Next steps:\033[0m\n'
  echo "  1. Enable billing export (manual, not retroactive): Cloud Console > Billing > Billing export >"
  echo "     Standard usage cost > Edit settings > project '$PROJECT_ID', dataset '$BILLING_EXPORT_DATASET'."
  if [[ "$(tf_out public_access)" == "true" ]]; then
    echo "  2. Open the app directly: $(tf_out service_url)"
  else
    echo "  2. Open the app:   $(tf_out proxy_command)   then browse http://localhost:8080"
    echo "     (or: scripts/run.sh proxy --project-id $PROJECT_ID --region $REGION; for a direct URL re-run with --allow-public-access)"
  fi
  echo "  3. Sign in as 'admin'. Read the generated password once (do not paste it anywhere):"
  echo "       gcloud secrets versions access latest --secret=${SECRET_IDS[1]} --project $PROJECT_ID"
  echo "  4. Connection tab values:"
  echo "       Project ID:               $PROJECT_ID"
  echo "       Read-only service account: $(tf_out readonly_sa_email)"
  out="$(tf_out expected_billing_table)"
  [[ -n "$out" ]] || out="<PROJECT>.$BILLING_EXPORT_DATASET.gcp_billing_export_v1_<BILLING_ACCOUNT_ID with _>"
  echo "       Billing export table:      $out  (exists only after the export has data)"
  echo "  Terraform state for this project is local, in workspace '$PROJECT_ID' under $TF_DIR (gitignored); keep it, or move it to a GCS backend."
}

# Lets tests source this file for the functions above without running the deployment.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
