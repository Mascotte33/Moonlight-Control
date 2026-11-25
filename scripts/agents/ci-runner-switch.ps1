param([Parameter(Mandatory)]$State, [Parameter(Mandatory)][scriptblock]$Send)
$local = '["self-hosted","linux","control"]'
$blocked = "payments have failed|spending limit"
foreach ($key in "ciRunnerProbe", "ciRunsSeen") {
    if (-not ($State.PSObject.Properties.Name -contains $key)) { $State | Add-Member $key $null }
}
$current = gh variable get CI_RUNNER 2>$null
$onLocal = $current -eq $local
$today = (Get-Date).ToString("yyyy-MM-dd")

if ($onLocal) {
    if ($State.ciRunnerProbe -ne $today) {
        $State.ciRunnerProbe = $today
        gh variable delete CI_RUNNER | Out-Null
        & $Send "postman" "CI runner" "INFO" "probing GitHub-hosted runners again" ""
    }
    return
}

$seen = @($State.ciRunsSeen)
$failed = @(gh run list --status failure --limit 10 --json databaseId,createdAt | ConvertFrom-Json | ForEach-Object { $_ } | Where-Object { $seen -notcontains $_.databaseId -and ([DateTime]::UtcNow - ([DateTime]$_.createdAt).ToUniversalTime()).TotalHours -lt 6 })
$hit = @()
foreach ($run in $failed) {
    $jobs = @(gh run view $run.databaseId --json jobs | ConvertFrom-Json | ForEach-Object { $_.jobs } | Where-Object { $_.conclusion -eq "failure" -and $_.steps.Count -eq 0 })
    foreach ($job in $jobs) {
        $notes = gh api "repos/{owner}/{repo}/check-runs/$($job.databaseId)/annotations" --jq '.[].message' 2>$null
        if ($notes -match $blocked) { $hit += $run.databaseId; break }
    }
}
$State.ciRunsSeen = @(($seen + @($failed | ForEach-Object { $_.databaseId })) | Select-Object -Last 50)
if (-not $hit) { return }

$body = $local
if ($PSVersionTable.PSVersion.Major -lt 7) { $body = $local -replace '"', '\"' }
gh variable set CI_RUNNER --body $body | Out-Null
if ($LASTEXITCODE -ne 0) { & $Send "postman" "CI runner" "FAILED" "GitHub Actions billing blocked, but setting CI_RUNNER failed" ""; return }
$State.ciRunnerProbe = $today
foreach ($id in $hit | Select-Object -Unique) { gh run rerun $id --failed | Out-Null }
& $Send "postman" "CI runner" "INFRA" "GitHub Actions billing blocked, jobs moved to the local runner and $(@($hit).Count) run(s) restarted" ""
