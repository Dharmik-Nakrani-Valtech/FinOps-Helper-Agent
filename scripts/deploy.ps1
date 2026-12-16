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
    [switch]$DetailedExport,
    [switch]$AllowPublicAccess,
    [string]$BillingExportTable = "",
    [string]$BillingExportProject = "",
    [string]$Model = "",
    [string[]]$RecommenderRoles = @(),
    [ValidateRange(0, 1024)][int]$MaxBytesBilledGiB = 0,
    [ValidateSet("", "ingestion", "usage_start_time")][string]$PartitionMode = "",
    [string]$VertexLocation = "",
    [string]$RecommenderLocations = "",
    [string[]]$InvokerMember = @(),
    [string]$ImageTag = "",
    # Cloud Build needs a few roles on the account its builds run as (newer projects give it none). They are granted by default.
    [switch]$SkipCloudBuildRoles,
    [string]$CloudBuildServiceAccount = "",
    [switch]$PlanOnly,
    [switch]$SkipBuild,
    [switch]$AutoApprove,
    # Concurrent Google API calls in Terraform (its default is 10). Lower it, e.g. 3, on a slow or flaky network.
    [ValidateRange(0, 32)][int]$Parallelism = 0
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

# Network trouble talking to Google, as Terraform words it. Re-running is safe: plan changes nothing and apply is idempotent.
$TransientErrorPattern = "context deadline exceeded|i/o timeout|TLS handshake timeout|connection reset by peer|unexpected EOF|Client\.Timeout exceeded|temporarily unavailable|502 Bad Gateway|503 Service Unavailable"

# -Retry captures the output to recognise network timeouts and tries again (up to 3 times). Use it only for runs that never
# ask a question: capturing output would hide Terraform's "Enter a value" prompt.
function Invoke-Terraform([string[]]$TfArgs, [switch]$Retry) {
    $attempts = if ($Retry) { 3 } else { 1 }
    for ($i = 1; $i -le $attempts; $i++) {
        if (-not $Retry) {
            & terraform "-chdir=$TfDir" @TfArgs
            Assert-Native "terraform $($TfArgs[0])"
            return
        }
        $lines = New-Object System.Collections.Generic.List[string]
        $previous = $ErrorActionPreference
        $ErrorActionPreference = "Continue"   # stderr lines must not abort the capture under Windows PowerShell 5.1
        try { & terraform "-chdir=$TfDir" @TfArgs 2>&1 | ForEach-Object { $text = "$_"; Write-Host $text; $lines.Add($text) } }
        finally { $ErrorActionPreference = $previous }
        if ($LASTEXITCODE -eq 0) { return }
        if ($i -lt $attempts -and (($lines -join "`n") -match $TransientErrorPattern)) {
            Write-Warning "Network timeout talking to Google (attempt $i of $attempts). Retrying in 20 seconds; nothing was changed by the failed run."
            Start-Sleep -Seconds 20
            continue
        }
        throw "terraform $($TfArgs[0]) failed (exit code $LASTEXITCODE)."
    }
}

function Get-ParallelismArgs { if ($Parallelism -gt 0) { return @("-parallelism=$Parallelism") } else { return @() } }

# Terraform and gcloud both call Google APIs over HTTPS. If these do not answer quickly, say so up front instead of letting
# a plan fail minutes later with "context deadline exceeded". A warning only: Terraform may use a proxy this check does not.
function Test-GoogleApiReachable([double]$SlowSeconds = 8) {
    foreach ($apiHost in "cloudresourcemanager.googleapis.com", "serviceusage.googleapis.com", "iam.googleapis.com") {
        $watch = [Diagnostics.Stopwatch]::StartNew()
        $answered = $true
        try { Invoke-WebRequest -Uri "https://$apiHost/" -UseBasicParsing -TimeoutSec 15 | Out-Null }
        catch { $answered = [bool]$_.Exception.Response }   # an HTTP error status still proves the network path works
        $seconds = [math]::Round($watch.Elapsed.TotalSeconds, 1)
        if (-not $answered) {
            Write-Warning "$apiHost did not answer within 15 s. Terraform will probably time out. Check VPN, proxy (HTTPS_PROXY) and firewall; try -Parallelism 3."
        }
        elseif ($seconds -ge $SlowSeconds) {
            Write-Warning "$apiHost answered slowly ($seconds s). If Terraform times out, re-run with -Parallelism 3."
        }
        else { Write-Host "  Network: $apiHost reachable ($seconds s)" }
    }
    if ($env:HTTPS_PROXY -or $env:HTTP_PROXY) { Write-Host "  A proxy is set in the environment; Terraform uses it for Google API calls." }
}

function Get-DefaultInvoker {
    $account = (& gcloud config get-value account 2>$null)
    if (-not $account) { return @() }
    $kind = if ($account -like "*.gserviceaccount.com") { "serviceAccount" } else { "user" }
    return @("${kind}:$account")
}

# Permissions the deployment needs on the project (documented IAM permission names). The Owner role covers all of them.
$RequiredPermissions = @(
    "serviceusage.services.get", "serviceusage.services.list", "serviceusage.services.enable",
    "iam.serviceAccounts.create", "resourcemanager.projects.setIamPolicy",
    "run.services.create", "secretmanager.secrets.create", "artifactregistry.repositories.create",
    "bigquery.datasets.create", "cloudbuild.builds.create"
)

# Which of $Needed the given token does NOT hold on the project.
function Get-MissingPermissions([string]$Token, [string[]]$Needed) {
    $uri = "https://cloudresourcemanager.googleapis.com/v1/projects/${ProjectId}:testIamPermissions"
    $headers = @{ Authorization = "Bearer $Token"; "x-goog-user-project" = $ProjectId }
    $r = Invoke-RestMethod -Method Post -Uri $uri -Headers $headers -ContentType "application/json" -Body (@{ permissions = $Needed } | ConvertTo-Json)
    $granted = @($r.permissions)
    return @($Needed | Where-Object { $granted -notcontains $_ })
}

# Terraform authenticates with application default credentials, which can be a different account from `gcloud auth login`.
# Check THAT identity up front: otherwise `terraform plan` fails later with 403 "The caller does not have permission".
function Assert-DeployPermissions([string]$GcloudAccount) {
    $token = (& gcloud auth application-default print-access-token 2>$null)
    if ($LASTEXITCODE -ne 0 -or -not $token) { throw "No application default credentials. Run 'gcloud auth application-default login'." }
    $email = $null
    try { $email = (Invoke-RestMethod -Method Post -Uri "https://oauth2.googleapis.com/tokeninfo" -Body @{ access_token = $token }).email } catch { }
    $who = if ($email) { $email } else { "unknown account" }
    Write-Host "  gcloud account:                   $GcloudAccount"
    Write-Host "  Terraform identity (ADC):         $who"
    if ($email -and $GcloudAccount -and $email -ne $GcloudAccount) {
        Write-Warning "gcloud and application default credentials are DIFFERENT accounts. Terraform uses the second. If that is not the project owner, run 'gcloud auth application-default login' as the owner."
    }
    if ($env:GOOGLE_APPLICATION_CREDENTIALS -or $env:GOOGLE_IMPERSONATE_SERVICE_ACCOUNT) {
        Write-Warning "GOOGLE_APPLICATION_CREDENTIALS or GOOGLE_IMPERSONATE_SERVICE_ACCOUNT is set; Terraform will use that identity instead."
    }
    try { $missing = Get-MissingPermissions $token $RequiredPermissions }
    catch {
        Write-Warning "Could not check this identity's permissions on $ProjectId ($($_.Exception.Message)); continuing."
        return
    }
    if ($missing.Count -gt 0) {
        throw ("The identity Terraform uses ($who) is missing permissions on project ${ProjectId}: $($missing -join ', ').`n" +
            "That is why terraform fails with 403 'The caller does not have permission'. Fix one of:`n" +
            "  1. Sign in as the project owner: gcloud auth application-default login (and gcloud auth login).`n" +
            "  2. Have an owner grant this identity access (Owner covers everything; narrower roles need all of the permissions above):`n" +
            "       gcloud projects add-iam-policy-binding $ProjectId --member=user:$who --role=roles/owner")
    }
    Write-Host "  Permissions on ${ProjectId}: OK for $who"
}

# When the deploy is told NOT to create the billing export dataset it must already exist with exactly this name,
# otherwise Terraform fails late (404 while granting read access). Check first and say which datasets do exist.
function Assert-BillingDatasetExists([string]$ExportProject, [string]$Dataset) {
    $token = (& gcloud auth application-default print-access-token 2>$null)
    if ($LASTEXITCODE -ne 0 -or -not $token) { return }
    $headers = @{ Authorization = "Bearer $token"; "x-goog-user-project" = $ProjectId }
    $base = "https://bigquery.googleapis.com/bigquery/v2/projects/$ExportProject/datasets"
    try {
        Invoke-RestMethod -Method Get -Uri "$base/$Dataset" -Headers $headers | Out-Null
        Write-Host "  Billing export dataset ${ExportProject}:${Dataset}: found"
        return
    }
    catch {
        $code = $null
        try { $code = [int]$_.Exception.Response.StatusCode } catch { }
        if ($code -ne 404) {
            Write-Warning "Could not check that dataset ${ExportProject}:${Dataset} exists ($($_.Exception.Message)); continuing."
            return
        }
    }
    $found = @()
    try {
        $listing = Invoke-RestMethod -Method Get -Uri "${base}?maxResults=50" -Headers $headers
        $found = @($listing.datasets | ForEach-Object { $_.datasetReference.datasetId })
    }
    catch { }
    $seen = if ($found.Count) { "Datasets in ${ExportProject}: $($found -join ', ')." } else { "No datasets in ${ExportProject} were visible to you." }
    throw ("Billing export dataset '${ExportProject}:${Dataset}' does not exist, but this deploy was told not to create it " +
        "(-UseExistingBillingDataset or -BillingExportProject). $seen`n" +
        "Fix one of:`n" +
        "  1. Name the real one: -BillingExportDataset <name>  (add -BillingExportProject <project> if it is in another project).`n" +
        "  2. No export dataset yet: remove -UseExistingBillingDataset so Terraform creates '${Dataset}', then switch on billing export in Cloud Console.")
}

# Terraform gives variable files priority over the TF_VAR_* values this script sets, so a terraform.tfvars in the env folder
# silently wins over every option you pass (old project, dataset, model, even the container image). Refuse to run with one.
function Assert-NoTfvarsOverride {
    $files = @(Get-ChildItem -Path $TfDir -File -ErrorAction SilentlyContinue | Where-Object {
            $_.Name -in @("terraform.tfvars", "terraform.tfvars.json") -or $_.Name -like "*.auto.tfvars" -or $_.Name -like "*.auto.tfvars.json" })
    if ($files.Count -eq 0) { return }
    $names = @()
    foreach ($f in $files) {
        if ($f.Name -like "*.json") { continue }
        $names += Select-String -Path $f.FullName -Pattern '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=' | ForEach-Object { $_.Matches[0].Groups[1].Value }
    }
    $list = if ($names.Count) { " It sets: $(($names | Sort-Object -Unique) -join ', ')." } else { "" }
    throw ("Found $(($files | ForEach-Object { $_.Name }) -join ', ') in $TfDir.$list`n" +
        "Terraform applies variable files OVER the options you pass to this script, so values in it (for example an old project, " +
        "dataset, model or the placeholder container image) would silently win. Move it out of the way and use the script options instead:`n" +
        "  Rename-Item '$($files[0].FullName)' '$($files[0].Name).disabled'")
}

# Zones (europe-west1-b) or regions (europe-west1), comma-separated, no spaces. Anything else would be sent to Google as a location.
function Assert-LocationsFormat([string]$Value) {
    if (-not $Value) { return }
    if ($Value -cnotmatch '^[a-z]+-[a-z]+[0-9](-[a-z])?(,[a-z]+-[a-z]+[0-9](-[a-z])?)*$') {  # -c: case-sensitive, like GCP and Terraform
        throw ("-RecommenderLocations '$Value' is not a list of GCP zones or regions. Use comma-separated zones such as " +
            "europe-west1-b,europe-west1-c (no spaces), or leave it out: the locations are then discovered from your VMs, disks and addresses.")
    }
}

# Terraform keeps what it created in a state file. One state per PROJECT (a workspace named after it) stops a deploy to
# project B from refreshing, replacing or destroying the resources recorded for project A.
function Select-ProjectWorkspace {
    $listing = & terraform "-chdir=$TfDir" workspace list
    Assert-Native "terraform workspace list"
    $names = @($listing | ForEach-Object { "$_".Trim().TrimStart("*").Trim() } | Where-Object { $_ })
    if ($names -contains $ProjectId) { Invoke-Terraform @("workspace", "select", $ProjectId) }
    else { Invoke-Terraform @("workspace", "new", $ProjectId) }
    Write-Host "  Terraform state (workspace): $ProjectId"
}

# Lets tests dot-source this file for the functions above without running the deployment.
if ($MyInvocation.InvocationName -eq ".") { return }

# ---------------------------------------------------------------- 1. preflight
Write-Step "1/5 Preflight"
Assert-Tool gcloud
Assert-Tool terraform
Assert-NoTfvarsOverride
Assert-LocationsFormat $RecommenderLocations
Test-GoogleApiReachable
$account = (& gcloud config get-value account 2>$null)
if (-not $account) { throw "No gcloud account. Run 'gcloud auth login' and 'gcloud auth application-default login'." }
Assert-DeployPermissions $account
if ($UseExistingBillingDataset -or $BillingExportProject) {
    $exportProject = if ($BillingExportProject) { $BillingExportProject } else { $ProjectId }
    Assert-BillingDatasetExists $exportProject $BillingExportDataset
}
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
if ($BillingExportProject) { $env:TF_VAR_billing_export_project_id = $BillingExportProject }
if ($DetailedExport) { $env:TF_VAR_billing_export_kind = "detailed" }
if ($AllowPublicAccess) {
    $env:TF_VAR_allow_public_access = "true"
    Write-Warning "-AllowPublicAccess: anyone on the internet can reach the app URL; the app login (roles, lockout) is the only gate. Use strong passwords. Re-running without this switch makes the app private again."
}
if ($Model) { $env:TF_VAR_model = $Model }
if ($RecommenderRoles.Count -gt 0) {
    # The compute role stays: the four Compute recommenders need it.
    $roles = @("roles/recommender.computeViewer") + @($RecommenderRoles | ForEach-Object { "$_".Trim() } | Where-Object { $_ }) | Sort-Object -Unique
    foreach ($r in $roles) { if ($r -cnotmatch '^roles/recommender\.([A-Za-z]*Viewer|viewer)$') { throw "-RecommenderRoles: '$r' is not a read-only recommender viewer role (roles/recommender.<name>Viewer or roles/recommender.viewer)." } }
    $env:TF_VAR_recommender_roles = (ConvertTo-Json -InputObject @($roles) -Compress)
}
if ($MaxBytesBilledGiB -gt 0) { $env:TF_VAR_max_bytes_billed_gib = "$MaxBytesBilledGiB" }
if ($PartitionMode) { $env:TF_VAR_partition_mode = $PartitionMode }
if ($VertexLocation) { $env:TF_VAR_vertex_ai_location = $VertexLocation }
if ($SkipCloudBuildRoles) { $env:TF_VAR_grant_cloud_build_roles = "false" }
if ($CloudBuildServiceAccount) { $env:TF_VAR_cloud_build_service_account_email = $CloudBuildServiceAccount }

Write-Host "  Project: $ProjectId  Region: $Region  Terraform: $TfDir"
Write-Step "Bootstrap APIs"
& gcloud services enable serviceusage.googleapis.com cloudresourcemanager.googleapis.com --project $ProjectId
Assert-Native "Enabling bootstrap APIs"
Invoke-Terraform @("init", "-input=false") -Retry
Select-ProjectWorkspace

if ($PlanOnly) {
    Write-Step "Plan only (no changes are made)"
    Invoke-Terraform (@("plan", "-input=false") + (Get-ParallelismArgs)) -Retry
    Write-Host ""
    Write-Host "Dry run finished. Re-run without -PlanOnly to deploy."
    return
}

$approve = if ($AutoApprove) { @("-auto-approve") } else { @() }

# ---------------------------------------------------------------- 2. terraform stage 1
Write-Step "2/5 Terraform stage 1: APIs, platform service account, registry, empty secrets, build roles"
$stage1 = @(
    "module.platform.google_project_service.required",
    "module.platform.google_service_account.platform",
    "module.platform.google_artifact_registry_repository.images",
    "module.platform.google_secret_manager_secret.django_secret_key",
    "module.platform.google_secret_manager_secret.admin_password",
    # the roles the image build needs; they must exist before step 4 (a build without them fails with 403)
    "module.platform.google_project_iam_member.build_source_reader",
    "module.platform.google_project_iam_member.build_log_writer",
    "module.platform.google_artifact_registry_repository_iam_member.build_image_writer"
) | ForEach-Object { "-target=$_" }
Invoke-Terraform (@("apply", "-input=false") + (Get-ParallelismArgs) + $stage1 + $approve) -Retry:$AutoApprove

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
Invoke-Terraform (@("apply", "-input=false") + (Get-ParallelismArgs) + $approve) -Retry:$AutoApprove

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
Write-Host "  Terraform state for this project is local, in workspace '$ProjectId' under $TfDir (gitignored); keep it, or move it to a GCS backend."
