param([string[]]$Finished = @())
$flatten = Join-Path $PSScriptRoot "flatten-pages.ps1"
$result = [pscustomobject]@{ done = @(); unknown = @($Finished) }

$labelledRaw = gh api --paginate --slurp "repos/{owner}/{repo}/issues?labels=in-progress&state=all&per_page=100"
if ($LASTEXITCODE -ne 0) { return $result }
$labelled = @(& $flatten -Json ($labelledRaw -join "`n") | Where-Object { $_.number -and -not $_.pull_request })
if (-not $labelled -and -not $Finished) { return $result }
$closedRaw = gh api "repos/{owner}/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page=100"
if ($LASTEXITCODE -ne 0) { return $result }
$merged = @(& $flatten -Json ($closedRaw -join "`n") | Where-Object { $_.merged_at -and $_.head.ref -match '^claude/issue-(\d+)(\D|$)' } | ForEach-Object { $_.head.ref -replace '^claude/issue-(\d+).*', '$1' })

$release = @($labelled | Where-Object { $_.state -eq "closed" -or $merged -contains "$($_.number)" } | ForEach-Object { "$($_.number)" })
$result.unknown = @()
foreach ($n in $Finished) {
    if ($merged -contains $n) { $result.done += $n; continue }
    $raw = gh api "repos/{owner}/{repo}/issues/$n"
    if ($LASTEXITCODE -ne 0) { $result.unknown += $n; continue }
    if ((($raw -join "`n") | ConvertFrom-Json).state -eq "closed") { $result.done += $n }
}
foreach ($n in $release + $result.done | Select-Object -Unique) {
    gh api -X DELETE "repos/{owner}/{repo}/issues/$n/labels/in-progress" | Out-Null
}
$result
