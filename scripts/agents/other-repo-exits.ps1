param([string[]]$Finished = @(), [scriptblock]$Send)
$repo = "Mascotte33/Moonlight"
$flatten = Join-Path $PSScriptRoot "flatten-pages.ps1"
$result = [pscustomobject]@{ later = @(); done = @() }
foreach ($id in $Finished) {
    $n = $id -replace '^ml'
    $ref = "issue Moonlight#$n"
    $raw = gh api "repos/$repo/pulls?head=Mascotte33:claude/issue-$n&state=all&per_page=100"
    if ($LASTEXITCODE -ne 0) { $result.later += $id; continue }
    $prs = @(& $flatten -Json ($raw -join "`n") | Where-Object { $_.number })
    $own = @($prs | Where-Object { $_.state -eq "open" })[0]
    if ($own -and -not $own.draft) {
        & $Send "builder" $ref "READY" "builder finished, Moonlight PR #$($own.number) is ready; the postman does not judge or merge it" $own.html_url
        continue
    }
    if (@($prs | Where-Object { $_.merged_at })) { $result.done += $id; continue }
    $issue = gh api "repos/$repo/issues/$n"
    if ($LASTEXITCODE -ne 0) { $result.later += $id; continue }
    if ((($issue -join "`n") | ConvertFrom-Json).state -eq "closed") { $result.done += $id; continue }
    if ($own) { & $Send "postman" $ref "STALLED" "builder exited, Moonlight PR #$($own.number) is still a draft" $own.html_url }
    else { & $Send "postman" $ref "STALLED" "builder exited without a PR" "" }
}
$result
