<#
.SYNOPSIS
  Finds which Gemini models your GCP project can actually call, so you can pick a working FINOPS_MODEL.

.DESCRIPTION
  A 404 "Publisher model ... was not found or your project does not have access to it" means the model ID is
  retired, not offered in that location, or not enabled for the project. This script lists the Gemini Flash
  models Vertex AI reports, sends each one a tiny test prompt (a few tokens, negligible cost) and prints which
  ones answer. It uses YOUR gcloud login, not the app's service account, so also confirm the app account has
  roles/aiplatform.user (the Terraform grants it).
  Nothing is changed in your project.

.EXAMPLE
  .\scripts\check_model.ps1 -ProjectId <PROJECT_ID>
  .\scripts\check_model.ps1 -ProjectId <PROJECT_ID> -Location europe-west1
  .\scripts\check_model.ps1 -ProjectId <PROJECT_ID> -Model "<MODEL_ID_1>","<MODEL_ID_2>"
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$ProjectId,
    [string]$Location = "global",
    [string[]]$Model = @(),
    [int]$Max = 12
)

$ErrorActionPreference = "Stop"

# Calls made with a user token must name the project to bill/quota against; the model list has no project in its URL.
function Get-AuthHeaders([string]$Token) {
    return @{ Authorization = "Bearer $Token"; "x-goog-user-project" = $ProjectId }
}

# Used only when the model list cannot be read. These are GUESSES taken from the model names in Google's docs
# navigation (not confirmed IDs); an unknown one just reports "not found".
$ProbeModels = @(
    "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3-flash",
    "gemini-2.5-flash", "gemini-2.5-flash-lite"
)

function Get-ApiHost([string]$Loc) {
    if ($Loc -eq "global") { return "https://aiplatform.googleapis.com" }
    return "https://$Loc-aiplatform.googleapis.com"
}

# Flash text models only: skip live, image, audio, tts and embedding variants.
function Select-FlashModelIds([object[]]$PublisherModels, [int]$Limit) {
    $ids = foreach ($m in $PublisherModels) {
        $id = ($m.name -split "/")[-1]
        if ($id -match "^gemini-.*flash" -and $id -notmatch "live|image|tts|audio|embedding|robotics") { $id }
    }
    $ids | Sort-Object -Unique -Descending | Select-Object -First $Limit
}

function Get-ErrorText($ErrorRecord) {
    $text = $ErrorRecord.ErrorDetails.Message
    if (-not $text) {
        # Windows PowerShell 5.1 leaves ErrorDetails empty; read the response body ourselves.
        $resp = $ErrorRecord.Exception.Response
        if ($resp -and $resp.PSObject.Methods["GetResponseStream"]) {
            try { $reader = New-Object IO.StreamReader($resp.GetResponseStream()); $text = $reader.ReadToEnd(); $reader.Dispose() } catch { $text = $null }
        }
    }
    if (-not $text) { return $ErrorRecord.Exception.Message }
    try { return ($text | ConvertFrom-Json | ForEach-Object { if ($_.error) { $_.error.message } else { $_[0].error.message } }) }
    catch { return $text }
}

function Test-Model([string]$Id, [string]$Token) {
    $uri = "$(Get-ApiHost $Location)/v1/projects/$ProjectId/locations/$Location/publishers/google/models/${Id}:generateContent"
    $body = @{
        contents         = @(@{ role = "user"; parts = @(@{ text = "Reply with the single word OK." }) })
        generationConfig = @{ maxOutputTokens = 32 }
    } | ConvertTo-Json -Depth 6
    try {
        Invoke-RestMethod -Method Post -Uri $uri -Headers (Get-AuthHeaders $Token) -ContentType "application/json" -Body $body | Out-Null
        return @{ Model = $Id; Works = $true; Detail = "answers" }
    }
    catch {
        $first = ("$(Get-ErrorText $_)" -split "`n")[0]
        if ($first.Length -gt 110) { $first = $first.Substring(0, 110) + "..." }
        return @{ Model = $Id; Works = $false; Detail = $first }
    }
}

# Lets tests dot-source this file for the functions above without calling Google.
if ($MyInvocation.InvocationName -eq ".") { return }

if (-not (Get-Command gcloud -ErrorAction SilentlyContinue)) { throw "gcloud was not found on PATH." }
$token = (& gcloud auth print-access-token 2>$null)
if ($LASTEXITCODE -ne 0 -or -not $token) { throw "No gcloud login. Run 'gcloud auth login' first." }

if ($Model.Count -eq 0) {
    Write-Host "Listing Gemini Flash models Vertex AI reports (location is only used for the test calls)..."
    try {
        $list = Invoke-RestMethod -Method Get -Headers (Get-AuthHeaders $token) `
            -Uri "https://aiplatform.googleapis.com/v1beta1/publishers/google/models?pageSize=200&listAllVersions=true"
        $Model = @(Select-FlashModelIds $list.publisherModels $Max)
    }
    catch {
        Write-Warning "Could not list models: $(Get-ErrorText $_)"
        Write-Warning "Probing likely model IDs instead (guesses from Google's docs names; unknown ones just report not found)."
        $Model = $ProbeModels
    }
    if ($Model.Count -eq 0) {
        Write-Warning "The list contained no Gemini Flash models; probing likely IDs instead."
        $Model = $ProbeModels
    }
}

Write-Host "Testing $($Model.Count) model(s) in project $ProjectId, location '$Location' ..."
$results = foreach ($id in $Model) {
    $r = Test-Model $id $token
    $mark = if ($r.Works) { "OK  " } else { "FAIL" }
    Write-Host ("  [{0}] {1,-40} {2}" -f $mark, $r.Model, $r.Detail)
    $r
}

$ok = @($results | Where-Object { $_.Works })
Write-Host ""
if ($ok.Count -eq 0) {
    Write-Warning "No model answered in '$Location'. Try -Location with a region (for example europe-west1), check that aiplatform.googleapis.com is enabled and your account may use Vertex AI, or pass other IDs with -Model."
    exit 1
}
Write-Host "Working models: $($ok.Model -join ', ')" -ForegroundColor Green
Write-Host "Use one in the deployment (keep your other options):"
Write-Host "  .\scripts\deploy.ps1 -ProjectId $ProjectId -Model $($ok[0].Model)$(if ($Location -ne 'global') { " -VertexLocation $Location" })"
Write-Host "Local runs: set FINOPS_MODEL=$($ok[0].Model)"
