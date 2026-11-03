<#
.SYNOPSIS
  Sets up the whole FinOps Helper in ONE existing GCP project (billing dataset, platform, read-only identity).

.DESCRIPTION
  Stages (re-runnable; each step skips work that is already done):
    1. preflight checks and bootstrap APIs
    2. terraform stage 1 (APIs, platform SA, Artifact Registry, empty secrets)
    3. generate and load the two secrets (values are never printed or written to Terraform state)
    4. build the image with Cloud Build
    5. terraform stage 2 (Cloud Run, read-only SA, impersonation, billing dataset)
  Enabling Cloud Billing export itself is NOT possible from here; the script prints that last manual step.
  No service account keys are created. Use -PlanOnly first for a dry run (no changes).

.EXAMPLE
  .\scripts\deploy.ps1 -ProjectId <PROJECT_ID> -PlanOnly
  .\scripts\deploy.ps1 -ProjectId <PROJECT_ID> -BillingAccountId <BILLING_ACCOUNT_ID> -RecommenderLocations "<ZONE>,<REGION>"
  # billing export dataset already exists (created by hand): name it exactly and do not create another
  .\scripts\deploy.ps1 -ProjectId <PROJECT_ID> -BillingExportDataset <EXISTING_DATASET> -UseExistingBillingDataset
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$ProjectId,
    [string]$Region = "europe-west1",
    [string]$BillingAccountId = "",
    [string]$BillingExportDataset = "billing_export",
    [string]$BillingExportLocation = "EU",
    [switch]$UseExistingBillingDataset,
    [switch]$AllowPublicAccess,
    [string]$BillingExportTable = "",
    [string]$Model = "",
    [string]$VertexLocation = "",
    [string]$RecommenderLocations = "",
    [string[]]$InvokerMember = @(),
    [string]$ImageTag = "",
    [switch]$PlanOnly,
    [switch]$SkipBuild,
    [switch]$AutoApprove
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$TfDir = Join-Path $RepoRoot "terraform/envs/single_project"
$ServiceName = "finops-helper"   # defaults of modules/platform (service_name, repository_id)
$SecretIds = @("$ServiceName-django-secret-key", "$ServiceName-admin-password")

function Write-Step([string]$Text) { Write-Host ""; Write-Host "== $Text" -ForegroundColor Cyan }

function Assert-Native([string]$What) {
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)." }
}

function Assert-Tool([string]$Name) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "'$Name' was not found on PATH. Install it and re-run."
    }
}

function New-RandomSecret {
    $bytes = New-Object byte[] 48
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
}

# Adds a generated value only when the secret has no enabled version yet. The value goes through a
# temp file with no trailing newline and is never printed.
function Add-SecretVersionIfMissing([string]$SecretId) {
    $existing = & gcloud secrets versions list $SecretId --project $ProjectId --filter="state=ENABLED" --format="value(name)" --limit=1
    Assert-Native "Listing versions of secret $SecretId"
    if ($existing) { Write-Host "  $SecretId already has a value; leaving it unchanged."; return }
    $tmp = [IO.Path]::GetTempFileName()
    try {
        [IO.File]::WriteAllText($tmp, (New-RandomSecret), (New-Object Text.UTF8Encoding($false)))
        & gcloud secrets versions add $SecretId --project $ProjectId --data-file=$tmp | Out-Null
        Assert-Native "Adding a version to secret $SecretId"
        Write-Host "  ${SecretId}: value generated and stored."
    }
    finally { Remove-Item $tmp -Force -ErrorAction SilentlyContinue }
}

function Invoke-Terraform([string[]]$TfArgs) {
    & terraform "-chdir=$TfDir" @TfArgs
    Assert-Native "terraform $($TfArgs[0])"
}

function Get-DefaultInvoker {
    $account = (& gcloud config get-value account 2>$null)
    if (-not $account) { return @() }
    $kind = if ($account -like "*.gserviceaccount.com") { "serviceAccount" } else { "user" }
    return @("${kind}:$account")
}

# Lets tests dot-source this file for the functions above without running the deployment.
if ($MyInvocation.InvocationName -eq ".") { return }

# ---------------------------------------------------------------- 1. preflight
Write-Step "1/5 Preflight"
Assert-Tool gcloud
Assert-Tool terraform
$account = (& gcloud config get-value account 2>$null)
if (-not $account) { throw "No gcloud account. Run 'gcloud auth login' and 'gcloud auth application-default login'." }
& gcloud auth application-default print-access-token 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) { throw "No application default credentials. Run 'gcloud auth application-default login'." }
& gcloud projects describe $ProjectId --format="value(projectId)" | Out-Null
Assert-Native "Reading project $ProjectId (does it exist and can you see it?)"
$billing = (& gcloud billing projects describe $ProjectId --format="value(billingEnabled)" 2>$null)
if ($billing -ne "True") {
    Write-Warning "Could not confirm billing is enabled on $ProjectId. Link a billing account first if the next steps fail."
}
if (-not $InvokerMember -or $InvokerMember.Count -eq 0) {
    $InvokerMember = Get-DefaultInvoker
    Write-Host "  No -InvokerMember given; only $($InvokerMember -join ', ') will be able to open the app."
}
if (-not $ImageTag) { $ImageTag = "v" + (Get-Date -Format "yyyyMMddHHmm") }
$Image = "$Region-docker.pkg.dev/$ProjectId/$ServiceName/${ServiceName}:$ImageTag"

# Terraform input through process environment variables: nothing is written to disk.
$env:TF_VAR_project_id = $ProjectId
$env:TF_VAR_region = $Region
$env:TF_VAR_billing_export_dataset_id = $BillingExportDataset
$env:TF_VAR_billing_export_location = $BillingExportLocation
$env:TF_VAR_recommender_locations = $RecommenderLocations
$env:TF_VAR_invoker_members = (ConvertTo-Json -InputObject @($InvokerMember) -Compress)
if ($BillingAccountId) { $env:TF_VAR_billing_account_id = $BillingAccountId }
if ($UseExistingBillingDataset) { $env:TF_VAR_create_billing_dataset = "false" }
if ($BillingExportTable) { $env:TF_VAR_billing_export_table = $BillingExportTable }
if ($AllowPublicAccess) {
    $env:TF_VAR_allow_public_access = "true"
    Write-Warning "-AllowPublicAccess: anyone on the internet can reach the app URL; the app login (roles, lockout) is the only gate. Use strong passwords. Re-running without this switch makes the app private again."
}
if ($Model) { $env:TF_VAR_model = $Model }
if ($VertexLocation) { $env:TF_VAR_vertex_ai_location = $VertexLocation }

Write-Host "  Project: $ProjectId  Region: $Region  Terraform: $TfDir"
Write-Step "Bootstrap APIs"
& gcloud services enable serviceusage.googleapis.com cloudresourcemanager.googleapis.com --project $ProjectId
Assert-Native "Enabling bootstrap APIs"
Invoke-Terraform @("init", "-input=false")

if ($PlanOnly) {
    Write-Step "Plan only (no changes are made)"
    Invoke-Terraform @("plan", "-input=false")
    Write-Host ""
    Write-Host "Dry run finished. Re-run without -PlanOnly to deploy."
    return
}

$approve = if ($AutoApprove) { @("-auto-approve") } else { @() }

# ---------------------------------------------------------------- 2. terraform stage 1
Write-Step "2/5 Terraform stage 1: APIs, platform service account, registry, empty secrets"
$stage1 = @(
    "module.platform.google_project_service.required",
    "module.platform.google_service_account.platform",
    "module.platform.google_artifact_registry_repository.images",
    "module.platform.google_secret_manager_secret.django_secret_key",
    "module.platform.google_secret_manager_secret.admin_password"
) | ForEach-Object { "-target=$_" }
Invoke-Terraform (@("apply", "-input=false") + $stage1 + $approve)

# ---------------------------------------------------------------- 3. secrets
Write-Step "3/5 Secrets (generated here, never printed)"
foreach ($id in $SecretIds) { Add-SecretVersionIfMissing $id }

# ---------------------------------------------------------------- 4. image
if ($SkipBuild) {
    Write-Step "4/5 Build skipped (-SkipBuild); expecting $Image to exist"
}
else {
    Write-Step "4/5 Build image with Cloud Build: $Image"
    $built = $false
    foreach ($attempt in 1..3) {
        & gcloud builds submit --tag $Image --project $ProjectId $RepoRoot
        if ($LASTEXITCODE -eq 0) { $built = $true; break }
        Write-Warning "Build attempt $attempt failed (a PERMISSION_DENIED right after enabling the API often passes on retry)."
        Start-Sleep -Seconds 20
    }
    if (-not $built) { throw "Image build failed 3 times. Check Cloud Build permissions for this project." }
}

# ---------------------------------------------------------------- 5. terraform stage 2
Write-Step "5/5 Terraform stage 2: Cloud Run, read-only identity, billing dataset"
$env:TF_VAR_platform_image = $Image
Invoke-Terraform (@("apply", "-input=false") + $approve)

# ---------------------------------------------------------------- summary
$out = (& terraform "-chdir=$TfDir" output -json) | ConvertFrom-Json
Assert-Native "terraform output"
Write-Host ""
Write-Host "Done. Next steps:" -ForegroundColor Green
Write-Host "  1. Enable billing export (manual, not retroactive): Cloud Console > Billing > Billing export >"
Write-Host "     Standard usage cost > Edit settings > project '$ProjectId', dataset '$BillingExportDataset'."
if ($out.public_access.value) {
    Write-Host "  2. Open the app directly: $($out.service_url.value)"
}
else {
    Write-Host "  2. Open the app:   $($out.proxy_command.value)   then browse http://localhost:8080"
    Write-Host "     (private: for a direct URL re-run with -AllowPublicAccess)"
}
Write-Host "  3. Sign in as 'admin'. Read the generated password once (do not paste it anywhere):"
Write-Host "       gcloud secrets versions access latest --secret=$($SecretIds[1]) --project $ProjectId"
Write-Host "  4. Connection tab values:"
Write-Host "       Project ID:               $ProjectId"
Write-Host "       Read-only service account: $($out.readonly_sa_email.value)"
$table = if ($out.expected_billing_table.value) { $out.expected_billing_table.value } else { "<PROJECT>.$BillingExportDataset.gcp_billing_export_v1_<BILLING_ACCOUNT_ID with _>" }
Write-Host "       Billing export table:      $table  (exists only after the export has data)"
Write-Host "  Terraform state is local in $TfDir (gitignored); keep it, or move it to a GCS backend."
