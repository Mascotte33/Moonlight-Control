param([int]$Limit = 20)
$ErrorActionPreference = "Stop"
function Invoke-Api($path, [switch]$Pages) {
    $raw = if ($Pages) { gh api --paginate --slurp $path } else { gh api $path }
    if ($LASTEXITCODE -ne 0) { exit 1 }
    $parsed = ($raw -join "`n") | ConvertFrom-Json
    if ($Pages) { foreach ($page in $parsed) { foreach ($item in $page) { $item } } } else { $parsed }
}
$out = foreach ($p in @(Invoke-Api "repos/{owner}/{repo}/pulls?state=open&per_page=$Limit")) {
    $one = Invoke-Api "repos/{owner}/{repo}/pulls/$($p.number)"
    $commits = @(Invoke-Api "repos/{owner}/{repo}/pulls/$($p.number)/commits?per_page=100" -Pages)
    $comments = @(Invoke-Api "repos/{owner}/{repo}/issues/$($p.number)/comments?per_page=100" -Pages)
    $runs = Invoke-Api "repos/{owner}/{repo}/commits/$($p.head.sha)/check-runs?per_page=100"
    $workflows = @{}
    $reruns = @{}
    foreach ($w in @((Invoke-Api "repos/{owner}/{repo}/actions/runs?head_sha=$($p.head.sha)&per_page=100").workflow_runs)) {
        $workflows["$($w.check_suite_id)"] = $w.name
        if ([int]$w.run_attempt -gt 1 -and $w.status -ne "completed") { $reruns["$($w.check_suite_id)"] = $true }
    }
    [pscustomobject]@{
        number = $p.number
        title = $p.title
        headRefName = $p.head.ref
        headRefOid = $p.head.sha
        isDraft = [bool]$p.draft
        labels = @($p.labels | ForEach-Object { [pscustomobject]@{ name = $_.name } })
        mergeable = if ($one.mergeable -eq $true) { "MERGEABLE" } elseif ($one.mergeable -eq $false) { "CONFLICTING" } else { "UNKNOWN" }
        statusCheckRollup = @($runs.check_runs | ForEach-Object { [pscustomobject]@{ name = $_.name; workflowName = "$($workflows["$($_.check_suite.id)"])"; status = "$($_.status)".ToUpper(); conclusion = "$($_.conclusion)".ToUpper(); startedAt = $_.started_at; completedAt = $_.completed_at; rerunning = [bool]$reruns["$($_.check_suite.id)"] } })
        comments = @($comments | ForEach-Object { [pscustomobject]@{ body = $_.body; createdAt = $_.created_at } })
        commits = @($commits | ForEach-Object { [pscustomobject]@{ oid = $_.sha; committedDate = $_.commit.committer.date; authors = @([pscustomobject]@{ login = "$($_.author.login)" }) } })
        url = $p.html_url
    }
}
ConvertTo-Json -InputObject @($out) -Depth 6 -Compress
