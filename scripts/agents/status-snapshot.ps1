param($Data, $Issues, $Prs, $Milestones, $Usage, $AllIssues, $PlanPath, $Progress, $Board)

function Add-Usage($agent) {
    $u = $Usage.($agent.role)
    if ($u) { foreach ($p in $u.PSObject.Properties) { $agent[$p.Name] = $p.Value } }
    [pscustomobject]$agent
}

$phase = $Milestones | Where-Object { $_.open_issues -gt 0 } | Sort-Object title | Select-Object -First 1
$phaseView = $null
if ($phase) {
    $number = if ($phase.title -match '(\d+)') { [int]$Matches[1] } else { 0 }
    $phaseView = [pscustomobject]@{ number = $number; name = $(if ($phase.description) { $phase.description } else { $phase.title }); done = $phase.closed_issues; total = $phase.closed_issues + $phase.open_issues }
}

$needs = @()
foreach ($pr in $Prs) {
    $ci = & (Join-Path $PSScriptRoot "ci-colour.ps1") -Checks $pr.statusCheckRollup
    $why = @()
    $tester = $pr.tester
    $reviewer = $pr.reviewer
    if ($pr.mergeable -eq "CONFLICTING") { $why += "Merge conflicts" }
    if ($tester -in "FAIL", "INVALID") { $why += "Tester $tester" }
    if ($reviewer -in "CHANGES-REQUESTED", "INVALID") { $why += "Reviewer asks for changes" }
    if ($ci -eq "red") { $why += "CI red" }
    if ($pr.labels.name -contains "needs-human") {
        $agent = if ($pr.headRefName -like "claude/issue-*") { "Builder" } else { "Lead" }
        $needs += [pscustomobject]@{ agent = $agent; title = "PR #$($pr.number) $($pr.title)"; why = ($why -join ". ") + ". CI $ci, tester $tester, reviewer $reviewer."; url = $pr.url }
    }
}
foreach ($i in @($Issues | Where-Object { $_.labels.name -contains "needs-human" })) {
    $needs += [pscustomobject]@{ agent = "Lead"; title = "Issue #$($i.number) $($i.title)"; why = ($i.labels.name -join ", "); url = $i.url }
}

$lead = $Data.lead
$lastLead = @($lead.runs) | Select-Object -Last 1
$leadState = switch ($lead.state) { "working" { "working" } "waiting" { "needs" } "stalled" { "needs" } default { "idle" } }
$leadAt = @(@($lastLead.endedAt, $lead.lastRead) | Where-Object { $_ } | Sort-Object { [datetime]$_ }) | Select-Object -Last 1
$leadTask = if ($lead.note) { $lead.note } elseif ($lastLead -and $lastLead.summary) { ($lastLead.summary -split "`n")[0] } else { "No run yet" }

$running = @($Data.builders | Where-Object { $_.running })
$builderPrs = @($Prs | Where-Object { $_.headRefName -like "claude/issue-*" } | ForEach-Object { "#$($_.number)" })
$builderTask = if ($running) { ($running | ForEach-Object { "#$($_.issue) $($_.activity)" }) -join " | " } else { "None running. Open builder PRs: " + $(if ($builderPrs) { $builderPrs -join ", " } else { "none" }) }
$builderAt = @($Data.builders | Where-Object { $_.activityAt } | ForEach-Object { $_.activityAt } | Sort-Object) | Select-Object -Last 1

function Get-CiAgent($role, $workflow) {
    $verdicts = @($Prs | ForEach-Object { $v = $_.$role; if ($v -ne "pending") { "#$($_.number) $v" } })
    $last = gh run list --workflow $workflow --limit 20 --json conclusion,updatedAt,url | ConvertFrom-Json | ForEach-Object { $_ } | Where-Object { $_.conclusion -in "success", "failure" } | Select-Object -First 1
    $state = if ($last -and $last.conclusion -eq "failure") { "failed" } else { "idle" }
    $task = if ($verdicts) { "Verdicts on open PRs: " + ($verdicts -join ", ") } else { "No verdicts on open PRs" }
    if ($state -eq "failed") { $task = "Last run failed. " + $task }
    Add-Usage @{ role = $role; state = $state; task = $task; url = $(if ($last) { $last.url } else { "" }); updated_at = $(if ($last) { $last.updatedAt } else { "" }) }
}

function Get-TaskState($issue) {
    if ($issue.state -eq "CLOSED") { return "done" }
    $labels = @($issue.labels.name) + @(($Issues | Where-Object { $_.number -eq $issue.number }).labels.name)
    if ($labels -contains "blocked") { return "blocked" }
    if ($labels -contains "in-progress" -or @($Prs | Where-Object { $_.headRefName -match "^claude/issue-$($issue.number)(\D|$)" }).Count -gt 0) { return "in progress" }
    "not started"
}

$phases = @(Get-Content $PlanPath | Where-Object { $_ -match '^\|\s*(\d+)\s*\|\s*([^|(:]+)' } | ForEach-Object {
    $n = [int]$Matches[1]; $name = $Matches[2].Trim()
    $tasks = @($AllIssues | Where-Object { $_.milestone -and $_.milestone.title -match "^Phase $($n)(\D|$)" } | Sort-Object number | ForEach-Object { [pscustomobject]@{ number = $_.number; title = $_.title; done = ($_.state -eq "CLOSED"); state = (Get-TaskState $_); url = $_.url } })
    $status = if ($tasks -and -not ($tasks | Where-Object { -not $_.done })) { "done" } else { "later" }
    $tokens = ($tasks | ForEach-Object { $Usage.builder_by_issue."$($_.number)" } | Measure-Object -Sum).Sum
    [pscustomobject]@{ number = $n; name = $name; status = $status; tasks = $tasks; tokens = [long]$tokens }
})
$lastDone = (@($phases | Where-Object { $_.status -eq "done" }) | Measure-Object number -Maximum).Maximum
$current = if ($phaseView) { $phaseView.number } else { (@($phases | Where-Object { $_.status -ne "done" -and $_.number -gt $lastDone }) | Select-Object -First 1).number }
foreach ($p in $phases) { if ($p.number -lt $current -or ($null -eq $current -and $p.number -le $lastDone)) { $p.status = "done" } elseif ($p.number -eq $current) { $p.status = "current" } }
if (-not $phaseView -and $null -ne $current) { $cp = $phases | Where-Object { $_.number -eq $current }; $phaseView = [pscustomobject]@{ number = $current; name = $cp.name; done = 0; total = 0 } }

$postmanInfo = Get-ScheduledTaskInfo -TaskName "Moonlight Control Postman" -ErrorAction SilentlyContinue
$postmanDb = Join-Path $env:LOCALAPPDATA "moonlight-control\postman.json"
$postmanState = if (Test-Path $postmanDb) { Get-Content $postmanDb -Raw | ConvertFrom-Json }
$postmanTask = if (-not $postmanInfo) { "Task not installed" } elseif ($postmanState.pausedUntil -gt [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) { "Paused until " + [DateTimeOffset]::FromUnixTimeSeconds($postmanState.pausedUntil).LocalDateTime } else { $(if ($postmanState.logins.main -gt [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) { "Main login limited until " + [DateTimeOffset]::FromUnixTimeSeconds($postmanState.logins.main).LocalDateTime + ", builders use the fallback. " }) + "Watching $(@($postmanState.openPrs).Count) open PRs. Last run result $($postmanInfo.LastTaskResult)" }
$postmanRunning = $postmanInfo -and ((Get-Date) - $postmanInfo.LastRunTime).TotalMinutes -lt 3

$machine = @($Issues | Where-Object { $_.labels.name -contains "machine" })

[pscustomobject]@{
    updated_at = (Get-Date).ToString("o")
    phase      = $phaseView
    overall    = [pscustomobject]@{ done = @($phases | Where-Object { $_.status -eq "done" }).Count; total = $phases.Count }
    needs_you  = $needs
    phases     = $phases
    progress   = $Progress
    board      = $(if ($Board) { & (Join-Path $PSScriptRoot "board-agents.ps1") -Board $Board -Builders $Data.builders -Prs $Prs } else { [pscustomobject]@{ columns = @(); error = "Board not loaded" } })
    agents    = @(
        (Add-Usage @{ role = "lead"; state = $leadState; wait_for = $(if ($lead.state -eq "waiting") { "usage limit" } else { "" }); task = $leadTask; updated_at = $(if ($leadAt) { $leadAt } else { "" }) }),
        [pscustomobject]@{ role = "postman"; state = $(if ($postmanRunning) { "working" } elseif ($postmanInfo) { "failed" } else { "off" }); task = $postmanTask; updated_at = $(if ($postmanInfo) { $postmanInfo.LastRunTime.ToString("o") } else { "" }) },
        (Add-Usage @{ role = "builder"; state = $(if ($running) { "working" } else { "idle" }); task = $builderTask; updated_at = $(if ($builderAt) { $builderAt } else { "" }) }),
        (Get-CiAgent "tester" "functional-test.yml"),
        (Get-CiAgent "reviewer" "review.yml"),
        (Add-Usage @{ role = "operator"; state = "idle"; task = $(if ($machine) { "$($machine.Count) machine issue(s) open" } else { "No machine issues open." }) }),
        (Add-Usage @{ role = "auditor"; state = "off"; task = "Not scheduled yet" }),
        (Add-Usage @{ role = "retro"; state = "off"; task = "No retro run yet" })
    )
}
