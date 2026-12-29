param([Parameter(Mandatory)][int]$Pr, [string]$Head = "")
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$agents = Join-Path (Split-Path $PSScriptRoot) "agents"

function Stop-Merge($why) {
    [Console]::Error.WriteLine("merge-pr: PR #$Pr not merged: $why")
    exit 1
}

trap { Stop-Merge "$_" }

function Read-Pages($path) {
    $raw = gh api --paginate --slurp $path
    if ($LASTEXITCODE -ne 0) { Stop-Merge "gh api $path failed" }
    & (Join-Path $agents "flatten-pages.ps1") -Json ($raw -join "`n")
}

$raw = gh api "repos/{owner}/{repo}/pulls/$Pr"
if ($LASTEXITCODE -ne 0) { Stop-Merge "the PR cannot be read" }
$info = ($raw -join "`n") | ConvertFrom-Json
if ($info.state -ne "open") { Stop-Merge "it is not open" }
if ($info.draft -ne $false) { Stop-Merge "it is a draft" }
if (@($info.labels | ForEach-Object { $_.name }) -contains "needs-human") { Stop-Merge "it is labelled needs-human" }
$sha = "$($info.head.sha)"
if (-not $sha) { Stop-Merge "it has no head SHA" }
if ($Head -and $Head -ne $sha) { Stop-Merge "the head moved from $Head to $sha" }

$workflows = @{}
foreach ($page in @(Read-Pages "repos/{owner}/{repo}/actions/runs?head_sha=$sha&per_page=100")) {
    foreach ($w in @($page.workflow_runs)) { $workflows["$($w.check_suite_id)"] = $w.name }
}
$checks = @(foreach ($page in @(Read-Pages "repos/{owner}/{repo}/commits/$sha/check-runs?per_page=100")) {
        foreach ($c in @($page.check_runs)) { [pscustomobject]@{ workflowName = "$($workflows["$($c.check_suite.id)"])"; name = "$($c.name)"; conclusion = "$($c.conclusion)"; startedAt = $c.started_at } }
    })
$ci = & (Join-Path $agents "ci-colour.ps1") -Checks $checks -Workflow "CI"
if ($ci -ne "green") { Stop-Merge "CI on $sha is $ci, not green" }

$comments = @(Read-Pages "repos/{owner}/{repo}/issues/$Pr/comments?per_page=100")
$review = & (Join-Path $agents "verdict.ps1") -Comments $comments -Kind review -Shas @($sha)
if ($review -ne "APPROVE") { Stop-Merge "REVIEW on $sha is $(if ($review) { $review } else { 'missing' }), not APPROVE" }
$test = & (Join-Path $agents "verdict.ps1") -Comments $comments -Kind test -Shas @($sha)
if ($test -notin "PASS", "SKIPPED") { Stop-Merge "FUNCTIONAL-TEST on $sha is $(if ($test) { $test } else { 'missing' }), not PASS or SKIPPED" }

gh api -X PUT "repos/{owner}/{repo}/pulls/$Pr/merge" -f merge_method=squash -f sha=$sha | Out-Null
if ($LASTEXITCODE -ne 0) { Stop-Merge "GitHub refused the merge of $sha" }
gh api -X DELETE "repos/{owner}/{repo}/git/refs/heads/$($info.head.ref)" | Out-Null
"merge-pr: PR #$Pr merged at $sha"
exit 0
