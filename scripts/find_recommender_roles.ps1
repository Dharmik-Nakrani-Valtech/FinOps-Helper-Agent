<#
.SYNOPSIS
  Finds which read-only recommender viewer role(s) contain the permissions the Recommendations tab says are missing.

.DESCRIPTION
  The tab reports lines like "Permission recommender.cloudsqlIdleInstanceRecommendations.list denied". This script asks Google's
  IAM service for the predefined roles whose names start with roles/recommender. and which contain those permissions, picks the
  narrowest read-only viewer role for each, and prints:
    - the value for the deploy option  -RecommenderRoles
    - gcloud commands that grant the roles right away to the read-only service account
  Only roles named roles/recommender.<name>Viewer are offered: the deploy accepts nothing broader than a viewer.
  Read-only; it changes nothing. It uses YOUR gcloud login.

.EXAMPLE
  .\scripts\find_recommender_roles.ps1 -ProjectId <PROJECT_ID> -Permission recommender.runServiceCostRecommendations.list,recommender.bigqueryPartitionClusterRecommendations.list
  .\scripts\find_recommender_roles.ps1 -ProjectId <PROJECT_ID>      # no permissions given: lists every recommender role
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$ProjectId,
    [string[]]$Permission = @(),
    [string]$ServiceAccount = ""
)

$ErrorActionPreference = "Stop"
if (-not $ServiceAccount) { $ServiceAccount = "finops-helper-ro@$ProjectId.iam.gserviceaccount.com" }

# What the deploy option -RecommenderRoles and the Terraform variable accept: read-only viewers only, i.e.
# roles/recommender.<name>Viewer and the generic roles/recommender.viewer (never admin or editor).
$AllowedRolePattern = '^roles/recommender\.([A-Za-z]*Viewer|viewer)$'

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

# Every predefined role with its permissions (one or two pages), keeping only the recommender ones.
function Get-RecommenderRoles([string]$Token) {
    $roles = @()
    $pageToken = $null
    do {
        $uri = "https://iam.googleapis.com/v1/roles?view=FULL&pageSize=1000"
        if ($pageToken) { $uri += "&pageToken=$([uri]::EscapeDataString($pageToken))" }
        $page = Invoke-RestMethod -Method Get -Uri $uri -Headers (Get-AuthHeaders $Token)
        foreach ($r in @($page.roles)) {
            if ("$($r.name)" -like "roles/recommender.*") {
                $roles += [pscustomobject]@{ Name = "$($r.name)"; Title = "$($r.title)"; Permissions = @($r.includedPermissions) }
            }
        }
        $pageToken = $page.nextPageToken
    } while ($pageToken)
    return $roles
}

# Smallest set of allowed viewer roles that together contain every permission, and what could not be covered.
function Select-Roles([object[]]$Roles, [string[]]$Wanted) {
    $viewers = @($Roles | Where-Object { $_.Name -cmatch $AllowedRolePattern })
    $chosen = @{}
    $missing = @()
    $remaining = @($Wanted)
    $covering = @{}
    foreach ($p in $Wanted) {
        $covering[$p] = @($viewers | Where-Object { $_.Permissions -contains $p } | Sort-Object { $_.Permissions.Count }, Name)
        if ($covering[$p].Count -eq 0) { $missing += $p }
    }
    $remaining = @($Wanted | Where-Object { $missing -notcontains $_ })
    while ($remaining.Count -gt 0) {
        # the role covering most of what is still needed; ties go to the narrower role
        $best = $null
        $bestCount = 0
        foreach ($r in $viewers) {
            $n = @($remaining | Where-Object { $r.Permissions -contains $_ }).Count
            if ($n -gt $bestCount -or ($n -eq $bestCount -and $n -gt 0 -and $best -and $r.Permissions.Count -lt $best.Permissions.Count)) { $best = $r; $bestCount = $n }
        }
        $chosen[$best.Name] = $best
        $remaining = @($remaining | Where-Object { $best.Permissions -notcontains $_ })
    }
    return [pscustomobject]@{ Chosen = @($chosen.Values | Sort-Object Name); Missing = $missing; Covering = $covering }
}

# Lets tests dot-source this file for the functions above without calling Google.
if ($MyInvocation.InvocationName -eq ".") { return }

if (-not (Get-Command gcloud -ErrorAction SilentlyContinue)) { throw "gcloud was not found on PATH." }
$token = (& gcloud auth print-access-token 2>$null)
if ($LASTEXITCODE -ne 0 -or -not $token) { throw "No gcloud login. Run 'gcloud auth login' first." }

try { $roles = @(Get-RecommenderRoles $token) }
catch { throw "Could not read the IAM role list: $(Get-ErrorText $_)" }
if ($roles.Count -eq 0) { throw "Google returned no roles starting with roles/recommender. Open the IAM roles reference and search 'recommender'." }

if ($Permission.Count -eq 0) {
    Write-Host "$($roles.Count) recommender roles. Roles marked [viewer] can be passed to -RecommenderRoles. Permissions shown are the *.list ones:"
    foreach ($r in ($roles | Sort-Object Name)) {
        $mark = if ($r.Name -cmatch $AllowedRolePattern) { "viewer" } else { "      " }
        Write-Host ("  [{0}] {1}  ({2})" -f $mark, $r.Name, $r.Title)
        foreach ($p in ($r.Permissions | Where-Object { $_ -like "*.list" } | Sort-Object)) { Write-Host "          $p" }
    }
    Write-Host ""
    Write-Host "Run again with -Permission <name>,<name> (the names the Recommendations tab shows) to get the roles to grant."
    return
}

$result = Select-Roles $roles $Permission
Write-Host "Permission -> narrowest read-only viewer role"
foreach ($p in $Permission) {
    $roleNames = @($result.Covering[$p] | ForEach-Object { $_.Name })
    if ($roleNames.Count) { Write-Host ("  {0}`n      {1}" -f $p, ($roleNames -join ", ")) }
    else { Write-Host ("  {0}`n      no read-only viewer role contains it (ask an administrator for a custom role)" -f $p) -ForegroundColor Yellow }
}
if ($result.Chosen.Count -eq 0) { Write-Warning "Nothing to grant."; exit 1 }

$names = @($result.Chosen | ForEach-Object { $_.Name })
Write-Host ""
Write-Host "Smallest set covering what can be covered: $($names -join ', ')" -ForegroundColor Green
Write-Host ""
Write-Host "1. Through the deploy (Terraform owns the grant, recommended):"
Write-Host "     .\scripts\deploy.ps1 -ProjectId $ProjectId <your usual options> -RecommenderRoles $($names -join ',')"
Write-Host ""
Write-Host "2. Right now (needs Owner or Project IAM Admin on the project):"
foreach ($n in $names) {
    Write-Host "     gcloud projects add-iam-policy-binding $ProjectId --member=serviceAccount:$ServiceAccount --role=$n --condition=None"
}
Write-Host ""
Write-Host "Then reload the Recommendations tab (results are cached for 2 minutes)."
if ($result.Missing.Count) { exit 2 }
