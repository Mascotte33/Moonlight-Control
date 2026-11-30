$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$state = Join-Path $env:LOCALAPPDATA "moonlight-control"
New-Item -ItemType Directory -Force $state | Out-Null
Set-Location $repo

function Get-Ci($rollup) {
    if (-not $rollup) { return "none" }
    if ($rollup | Where-Object { $_.conclusion -in "FAILURE", "CANCELLED", "TIMED_OUT" }) { return "red" }
    if ($rollup | Where-Object { $_.status -ne "COMPLETED" }) { return "running" }
    "green"
}

function ConvertTo-Run($result, $endedAt) {
    $u = $result.usage
    $tokens = 0
    if ($u) { $tokens = [int64]$u.input_tokens + [int64]$u.output_tokens + [int64]$u.cache_creation_input_tokens + [int64]$u.cache_read_input_tokens }
    $summary = [string]$result.result
    if ($summary.Length -gt 400) { $summary = $summary.Substring(0, 400) + "..." }
    [pscustomobject]@{
        endedAt  = $endedAt.ToString("o")
        costUsd  = [double]$result.total_cost_usd
        tokens   = $tokens
        turns    = [int]$result.num_turns
        minutes  = [math]::Round([double]$result.duration_ms / 60000, 1)
        isError  = [bool]$result.is_error
        summary  = $summary
    }
}

function Get-Activity($assistantLine) {
    try { $m = ($assistantLine | ConvertFrom-Json).message } catch { return "" }
    $text = $m.content | Where-Object { $_.type -eq "text" -and $_.text } | Select-Object -Last 1
    if ($text) { return $text.text }
    $tool = $m.content | Where-Object { $_.type -eq "tool_use" } | Select-Object -Last 1
    if (-not $tool) { return "" }
    $what = $tool.input.description
    if (-not $what) { $what = $tool.input.command }
    if (-not $what) { $what = $tool.input.file_path }
    "$($tool.name): $what"
}

function Get-Builders {
    $sh = (Get-Content (Join-Path $PSScriptRoot "builder-status.sh") -Raw) -replace "`r", ""
    $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($sh))
    $lines = @(wsl.exe -d Ubuntu-24.04 -e bash -c "echo $b64 | base64 -d | bash" 2>$null)
    $info = @{ running = @(); logs = @{} }
    foreach ($line in $lines) {
        if ($line -notmatch '^(\w+) ?(\d*) ?(.*)$') { continue }
        $kind = $Matches[1]; $issue = $Matches[2]; $rest = $Matches[3]
        if ($kind -eq "RUNNING") { $info.running = @("$issue $rest".Trim() -split '\s+' | Where-Object { $_ }); continue }
        if (-not $info.logs.ContainsKey($issue)) { $info.logs[$issue] = @{ runs = @(); turns = 0; activity = ""; activityAt = $null } }
        $log = $info.logs[$issue]
        switch ($kind) {
            "MTIME" { $log.activityAt = [DateTimeOffset]::FromUnixTimeSeconds([int64]$rest).LocalDateTime }
            "TURNS" { $log.turns = [int]$rest }
            "LAST" { $log.activity = Get-Activity $rest }
            "TEXT" { $log.activity = $rest }
            "RESULT" {
                try {
                    $r = $rest | ConvertFrom-Json
                    $log.runs += ConvertTo-Run $r ([DateTimeOffset]::FromUnixTimeSeconds([int64]$r.logged_at).LocalDateTime)
                } catch { }
            }
        }
    }
    $info
}

function Get-LeadRuns {
    Get-ChildItem $state -Filter "lead-*.log" | Sort-Object LastWriteTime | ForEach-Object {
        $line = Get-Content $_.FullName | Where-Object { $_ -match '^\s*\{.*"type":"result"' } | Select-Object -Last 1
        if ($line) {
            try { ConvertTo-Run ($line | ConvertFrom-Json) $_.LastWriteTime } catch { }
        }
        else {
            [pscustomobject]@{ endedAt = $_.LastWriteTime.ToString("o"); costUsd = $null; tokens = $null; turns = $null; minutes = $null; isError = $false; summary = ((Get-Content $_.FullName -Tail 2) -join " ") }
        }
    }
}

function Get-Total($runs, $since) {
    $sum = 0.0
    foreach ($r in $runs) { if ($r.costUsd -and [datetime]$r.endedAt -ge $since) { $sum += $r.costUsd } }
    [math]::Round($sum, 2)
}

$issues = @(gh issue list --state open --limit 100 --json number,title,labels,url | ConvertFrom-Json | ForEach-Object { $_ })
$prs = @(gh pr list --state open --limit 50 --json number,title,isDraft,headRefName,headRefOid,updatedAt,statusCheckRollup,labels,url,mergeable | ConvertFrom-Json | ForEach-Object { $_ })
foreach ($pr in $prs) {
    $comments = @(gh api --paginate --slurp "repos/{owner}/{repo}/issues/$($pr.number)/comments" | ConvertFrom-Json | ForEach-Object { $_ })
    foreach ($v in @(@("tester", "test"), @("reviewer", "review"))) {
        $value = & (Join-Path $PSScriptRoot "verdict.ps1") -Comments $comments -Kind $v[1] -Shas @($pr.headRefOid)
        $pr | Add-Member $v[0] $(if ($value) { $value } else { "pending" }) -Force
    }
}
$merged = @(gh pr list --state merged --limit 10 --json number,title,mergedAt,url | ConvertFrom-Json | ForEach-Object { $_ })
$allIssues = @(gh issue list --state all --limit 300 --json number,title,state,milestone,url | ConvertFrom-Json | ForEach-Object { $_ })
$milestones = @(gh api "repos/{owner}/{repo}/milestones?state=all" | ConvertFrom-Json | ForEach-Object { $_ })
$builderInfo = Get-Builders
$leadRuns = @(Get-LeadRuns)
$tokenScript = "/mnt/" + $PSScriptRoot.Substring(0, 1).ToLower() + ($PSScriptRoot.Substring(2) -replace "\\", "/") + "/agent-tokens.py"
$usage = (wsl.exe -d Ubuntu-24.04 -e python3 $tokenScript 2>$null | Out-String | ConvertFrom-Json)

function ConvertTo-PrCard($pr) {
    if (-not $pr) { return $null }
    [pscustomobject]@{
        number   = $pr.number
        title    = $pr.title
        url      = $pr.url
        draft    = [bool]$pr.isDraft
        ci       = Get-Ci $pr.statusCheckRollup
        tester   = $pr.tester
        reviewer = $pr.reviewer
        updated  = $pr.updatedAt
        needsYou = [bool]($pr.labels.name -contains "needs-human")
    }
}

$builderIssues = @($issues | Where-Object { $_.labels.name -contains "in-progress" -or $builderInfo.running -contains [string]$_.number })
$builderPrs = @()
$builders = @(foreach ($i in $builderIssues) {
        $pr = $prs | Where-Object { $_.headRefName -eq "claude/issue-$($i.number)" } | Select-Object -First 1
        if ($pr) { $builderPrs += $pr.number }
        $log = $builderInfo.logs[[string]$i.number]
        $runs = @()
        if ($log) { $runs = @($log.runs) }
        [pscustomobject]@{
            issue      = $i.number
            title      = $i.title
            url        = $i.url
            running    = [bool]($builderInfo.running -contains [string]$i.number)
            turns      = $(if ($log) { $log.turns } else { 0 })
            activity   = $(if ($log) { $log.activity } else { "" })
            activityAt = $(if ($log -and $log.activityAt) { $log.activityAt.ToString("o") } else { $null })
            runs       = $runs
            pr         = ConvertTo-PrCard $pr
        }
    })

$leadState = "idle"; $leadNote = ""
if (Test-Path (Join-Path $state "lead.lock")) { $leadState = "working"; $leadNote = "Running now" }
elseif (Test-Path (Join-Path $state "lead-next-run.txt")) { $leadState = "waiting"; $leadNote = "Usage limit, resumes " + (Get-Content (Join-Path $state "lead-next-run.txt") -Raw).Trim() }

$needs = @()
$needs += @($issues | Where-Object { $_.labels.name -contains "needs-human" } | ForEach-Object { [pscustomobject]@{ kind = "Issue"; number = $_.number; title = $_.title; url = $_.url } })
$needs += @($prs | Where-Object { $_.labels.name -contains "needs-human" } | ForEach-Object { [pscustomobject]@{ kind = "PR"; number = $_.number; title = $_.title; url = $_.url } })
$needs += @($issues | Where-Object { $_.labels.name -contains "machine" } | ForEach-Object { [pscustomobject]@{ kind = "Machine task"; number = $_.number; title = $_.title; url = $_.url } })

$phase = $milestones | Where-Object { $_.open_issues -gt 0 } | Sort-Object title | Select-Object -First 1
$allBuilderRuns = @($builders | ForEach-Object { $_.runs })
$today = (Get-Date).Date

$data = [pscustomobject]@{
    updated  = (Get-Date).ToString("o")
    phase    = $(if ($phase) { [pscustomobject]@{ title = $phase.title; done = $phase.closed_issues; total = $phase.closed_issues + $phase.open_issues } } else { $null })
    needs    = $needs
    lead     = [pscustomobject]@{ state = $leadState; note = $leadNote; runs = @($leadRuns | Select-Object -Last 8) }
    builders = $builders
    prs      = @($prs | Where-Object { $builderPrs -notcontains $_.number } | ForEach-Object { ConvertTo-PrCard $_ })
    done     = @($merged | ForEach-Object { [pscustomobject]@{ number = $_.number; title = $_.title; url = $_.url; mergedAt = $_.mergedAt } })
    queue    = @($issues | Where-Object { $_.labels.name -contains "agent-ready" -and $_.labels.name -notcontains "in-progress" } | ForEach-Object { [pscustomobject]@{ number = $_.number; title = $_.title; url = $_.url } })
    usage    = $usage
    spend    = [pscustomobject]@{
        leadToday     = Get-Total $leadRuns $today
        buildersToday = Get-Total $allBuilderRuns $today
        leadWeek      = Get-Total $leadRuns $today.AddDays(-6)
        buildersWeek  = Get-Total $allBuilderRuns $today.AddDays(-6)
    }
}

$utf8 = New-Object Text.UTF8Encoding $false
$js = "window.renderPanel(" + ($data | ConvertTo-Json -Depth 8 -Compress) + ");"
$tmp = Join-Path $state "panel-data.js.tmp"
[IO.File]::WriteAllText($tmp, $js, $utf8)
Move-Item -Force $tmp (Join-Path $state "panel-data.js")
Copy-Item -Force (Join-Path $PSScriptRoot "panel.html") (Join-Path $state "panel.html")

$progress = & (Join-Path $PSScriptRoot "get-progress.ps1") -EvidenceDir (Join-Path $state "evidence")
$board = & (Join-Path $PSScriptRoot "get-board.ps1")
$status = & (Join-Path $PSScriptRoot "status-snapshot.ps1") -Data $data -Issues $issues -Prs $prs -Milestones $milestones -Usage $usage -AllIssues $allIssues -PlanPath (Join-Path $repo "docs/plan.md") -Progress $progress -Board $board
$tmp = Join-Path $state "status.json.tmp"
[IO.File]::WriteAllText($tmp, ($status | ConvertTo-Json -Depth 8 -Compress), $utf8)
Move-Item -Force $tmp (Join-Path $state "status.json")
