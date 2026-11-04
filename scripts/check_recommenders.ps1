<#
.SYNOPSIS
  Finds out which Google Recommender recommenders answer for YOUR project, and in which locations.

.DESCRIPTION
  Read-only. For each candidate recommender and each location where your project has resources, it asks Google for
  the first recommendation and reports what came back:
    OK    the recommender and location are valid (the count may be 0: valid but nothing to recommend yet)
    403   valid, but your account lacks a permission; Google names it, which tells you which viewer role to grant
    400   this recommender does not use that kind of location (for example a zone where it wants a region)
    404   the recommender or location is unknown
  The results show which recommenders are worth adding to the app and what location type and role each needs.
  It uses YOUR gcloud login, not the app's service account. Nothing is changed in your project.

.EXAMPLE
  .\scripts\check_recommenders.ps1 -ProjectId <PROJECT_ID>
  .\scripts\check_recommenders.ps1 -ProjectId <PROJECT_ID> -Location europe-west1,us
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$ProjectId,
    [string[]]$Location = @(),
    [int]$MaxLocations = 12
)

$ErrorActionPreference = "Stop"

# IDs from docs.cloud.google.com/recommender/docs/recommenders. Whether each one is supported, and where, is what this finds out.
$Candidates = [ordered]@{
    "google.compute.instance.IdleResourceRecommender"            = "Idle VM (already in the app)"
    "google.compute.disk.IdleResourceRecommender"                = "Idle disk (already in the app)"
    "google.compute.address.IdleResourceRecommender"             = "Idle IP address (already in the app)"
    "google.compute.instance.MachineTypeRecommender"             = "VM rightsizing (already in the app)"
    "google.cloudsql.instance.IdleRecommender"                   = "Unused Cloud SQL instances"
    "google.cloudsql.instance.OverprovisionedRecommender"        = "Overprovisioned Cloud SQL instances"
    "google.run.service.CostRecommender"                         = "Cloud Run: CPU always allocated"
    "google.container.DiagnosisRecommender"                      = "Unused GKE clusters"
    "google.bigquery.table.PartitionClusterRecommender"          = "BigQuery: partition or cluster tables"
    "google.bigquery.capacityCommitments.Recommender"            = "BigQuery slot commitments"
    "google.storage.bucket.SoftDeleteRecommender"                = "Cloud Storage soft delete"
    "google.compute.image.IdleResourceRecommender"               = "Unused custom images"
    "google.compute.commitment.UsageCommitmentRecommender"       = "Compute committed use discounts"
}

function Get-AuthHeaders([string]$Token) {
    return @{ Authorization = "Bearer $Token"; "x-goog-user-project" = $ProjectId }
}

function Get-ErrorText($ErrorRecord) {
    $text = $ErrorRecord.ErrorDetails.Message
    if (-not $text) {
        $resp = $ErrorRecord.Exception.Response
        if ($resp -and $resp.PSObject.Methods["GetResponseStream"]) {
            try { $reader = New-Object IO.StreamReader($resp.GetResponseStream()); $text = $reader.ReadToEnd(); $reader.Dispose() } catch { $text = $null }
        }
    }
    if (-not $text) { return $ErrorRecord.Exception.Message }
    try { $j = $text | ConvertFrom-Json; if ($j.error) { return "$($j.error.message)" } } catch { }
    return $text
}

# Where the project has resources: the places worth asking about (lowercased, as the Recommender API writes them).
function Get-InventoryLocations([string]$Token) {
    $uri = "https://cloudasset.googleapis.com/v1/projects/${ProjectId}:searchAllResources?pageSize=500"
    $r = Invoke-RestMethod -Method Get -Uri $uri -Headers (Get-AuthHeaders $Token)
    $found = foreach ($x in @($r.results)) {
        $l = "$($x.location)".ToLowerInvariant()
        if ($l -match '^[a-z0-9][a-z0-9-]*$') { $l }
    }
    return @($found | Sort-Object -Unique)
}

function Test-Recommender([string]$Id, [string]$Loc, [string]$Token) {
    $uri = "https://recommender.googleapis.com/v1/projects/$ProjectId/locations/$Loc/recommenders/$Id/recommendations?pageSize=1"
    try {
        $r = Invoke-RestMethod -Method Get -Uri $uri -Headers (Get-AuthHeaders $Token)
        return @{ Status = 200; Detail = "$(@($r.recommendations).Count) recommendation(s) in the first page" }
    }
    catch {
        $code = 0
        try { $code = [int]$_.Exception.Response.StatusCode } catch { }
        $first = ("$(Get-ErrorText $_)" -split "`n")[0]
        if ($first.Length -gt 130) { $first = $first.Substring(0, 130) + "..." }
        return @{ Status = $code; Detail = $first }
    }
}

# Lets tests dot-source this file for the functions above without calling Google.
if ($MyInvocation.InvocationName -eq ".") { return }

if (-not (Get-Command gcloud -ErrorAction SilentlyContinue)) { throw "gcloud was not found on PATH." }
$token = (& gcloud auth print-access-token 2>$null)
if ($LASTEXITCODE -ne 0 -or -not $token) { throw "No gcloud login. Run 'gcloud auth login' first." }

$locations = @($Location | ForEach-Object { "$_".ToLowerInvariant() })
try { $locations += Get-InventoryLocations $token }
catch { Write-Warning "Could not read the resource inventory ($(Get-ErrorText $_)); using only 'global' and any -Location you gave." }
$locations = @(@("global") + $locations | Where-Object { $_ } | Select-Object -Unique | Select-Object -First $MaxLocations)

Write-Host "Project $ProjectId, locations probed: $($locations -join ', ')"
Write-Host "($($Candidates.Count) recommenders x $($locations.Count) locations, read-only GET calls)"
Write-Host ""

$ok = @(); $needsRole = @()
foreach ($id in $Candidates.Keys) {
    Write-Host "$id  -  $($Candidates[$id])"
    foreach ($loc in $locations) {
        $r = Test-Recommender $id $loc $token
        $label = switch ($r.Status) { 200 { "OK  " } 403 { "403 " } 400 { "400 " } 404 { "404 " } default { "$($r.Status)" } }
        Write-Host ("    {0,-22} {1}  {2}" -f $loc, $label, $r.Detail)
        if ($r.Status -eq 200) { $ok += [pscustomobject]@{ Id = $id; Location = $loc } }
        if ($r.Status -eq 403) { $needsRole += [pscustomobject]@{ Id = $id; Detail = $r.Detail } }
    }
}

Write-Host ""
Write-Host "Summary" -ForegroundColor Cyan
if ($ok.Count) {
    Write-Host "Valid (answered, possibly with 0 recommendations):"
    $ok | Group-Object Id | ForEach-Object { Write-Host "  $($_.Name)  at: $(($_.Group.Location) -join ', ')" }
}
else { Write-Host "No recommender answered 200 for these locations." }
if ($needsRole.Count) {
    Write-Host "Valid but your account lacks a permission (Google names it; grant the matching recommender viewer role):"
    $needsRole | Group-Object Id | ForEach-Object { Write-Host "  $($_.Name): $($_.Group[0].Detail)" }
}
Write-Host "Send this output to whoever maintains the app; it shows which recommenders to add and where."
