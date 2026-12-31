$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$state = Join-Path $env:LOCALAPPDATA "moonlight-control"
New-Item -ItemType Directory -Force $state | Out-Null
Set-Location $repo
& (Join-Path $PSScriptRoot "start-panel-server.ps1")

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

function Invoke-Gh($arguments) {
    $errFile = [IO.Path]::GetTempFileName()
    try {
        $raw = & gh @arguments 2>$errFile | Out-String
        if ($LASTEXITCODE -ne 0) {
            $detail = @(Get-Content $errFile | Where-Object { $_.Trim() })[0]
            throw "gh api $($arguments[-1]) exit code ${LASTEXITCODE}: $detail"
        }
        $raw
    }
    finally { Remove-Item $errFile -ErrorAction SilentlyContinue }
}

function Get-Rest($path) {
    @(& (Join-Path $PSScriptRoot "flatten-pages.ps1") -Json ((Invoke-Gh @("api", "--paginate", "--slurp", $path)) -join "`n"))
}

function Get-RestPages($path, $maxPages) {
    $all = @()
    foreach ($page in 1..$maxPages) {
        $items = @((Invoke-Gh @("api", "$path&page=$page")) | ConvertFrom-Json | ForEach-Object { $_ })
        $all += $items
        if ($items.Count -lt 100) { break }
    }
    $all
}

function ConvertTo-Mergeable($value) {
    if ($value -eq $true) { return "MERGEABLE" }
    if ($value -eq $false) { return "CONFLICTING" }
    "UNKNOWN"
}

function Get-OpenPrs {
    foreach ($p in @(Get-Rest "repos/{owner}/{repo}/pulls?state=open&per_page=100" | Select-Object -First 50)) {
        $detail = Get-Rest "repos/{owner}/{repo}/pulls/$($p.number)"
        $runs = @(Get-Rest "repos/{owner}/{repo}/commits/$($p.head.sha)/check-runs?per_page=100" | ForEach-Object { $_.check_runs } | ForEach-Object { $_ })
        $workflows = @{}
        $reruns = @{}
        if (@($runs | Where-Object { $_.conclusion -and $_.conclusion -notin "success", "skipped", "neutral" }).Count) {
            foreach ($w in @(Get-Rest "repos/{owner}/{repo}/actions/runs?head_sha=$($p.head.sha)&per_page=100" | ForEach-Object { $_.workflow_runs })) {
                $workflows["$($w.check_suite_id)"] = $w.name
                if ([int]$w.run_attempt -gt 1 -and $w.status -ne "completed") { $reruns["$($w.check_suite_id)"] = $true }
            }
        }
        $rollup = @($runs | ForEach-Object { [pscustomobject]@{ name = $_.name; workflowName = "$($workflows["$($_.check_suite.id)"])"; status = ([string]$_.status).ToUpper(); conclusion = ([string]$_.conclusion).ToUpper(); startedAt = $_.started_at; rerunning = [bool]$reruns["$($_.check_suite.id)"] } })
        [pscustomobject]@{
            number            = $p.number
            title             = $p.title
            isDraft           = [bool]$p.draft
            headRefName       = $p.head.ref
            headRefOid        = $p.head.sha
            updatedAt         = $p.updated_at
            statusCheckRollup = $rollup
            labels            = @($p.labels)
            url               = $p.html_url
            mergeable         = ConvertTo-Mergeable $detail.mergeable
        }
    }
}

function Add-StaleJson($json, $staleJson) {
    $at = $json.LastIndexOf(',"stale":')
    $clean = if ($at -ge 0) { $json.Substring(0, $at) + "}" } else { $json }
    $clean.Substring(0, $clean.LastIndexOf("}")) + ',"stale":' + $staleJson + "}"
}

function Save-Atomic($path, $text) {
    $tmp = "$path.tmp"
    [IO.File]::WriteAllText($tmp, $text, $utf8)
    Move-Item -Force $tmp $path
}

function Read-Updated($dataPath) {
    if (-not (Test-Path $dataPath)) { return $null }
    $m = [regex]::Match((Get-Content $dataPath -Raw), '"updated":"([^"]+)"')
    if ($m.Success) { $m.Groups[1].Value } else { $null }
}

function Write-Stale($reason) {
    $now = (Get-Date).ToString("o")
    $markerPath = Join-Path $state "panel-last-good.txt"
    $dataPath = Join-Path $state "panel-data.js"
    $statusPath = Join-Path $state "status.json"
    $since = if (Test-Path $markerPath) { (Get-Content $markerPath -Raw).Trim() } else { Read-Updated $dataPath }
    if (-not $since) { $since = $now }
    $stale = [pscustomobject]@{ reason = [string]$reason; since = $since; at = $now }
    $staleJson = $stale | ConvertTo-Json -Compress
    if (Test-Path $dataPath) {
        $text = (Get-Content $dataPath -Raw).Trim()
        $open = $text.IndexOf("(")
        $close = $text.LastIndexOf(")")
        if ($open -ge 0 -and $close -gt $open) {
            $inner = Add-StaleJson $text.Substring($open + 1, $close - $open - 1) $staleJson
            Save-Atomic $dataPath ($text.Substring(0, $open + 1) + $inner + ");")
        }
    }
    if (Test-Path $statusPath) {
        Save-Atomic $statusPath (Add-StaleJson (Get-Content $statusPath -Raw).Trim() $staleJson)
    }
}

$utf8 = New-Object Text.UTF8Encoding $false
try {
    $issues = @(Get-Rest "repos/{owner}/{repo}/issues?state=open&per_page=100" | Where-Object { -not $_.pull_request } | Select-Object -First 100 | ForEach-Object {
            [pscustomobject]@{ number = $_.number; title = $_.title; labels = @($_.labels); url = $_.html_url }
        })
    $prs = @(Get-OpenPrs)
    foreach ($pr in $prs) {
        $comments = Get-Rest "repos/{owner}/{repo}/issues/$($pr.number)/comments"
        foreach ($v in @(@("tester", "test"), @("reviewer", "review"))) {
            $value = & (Join-Path $PSScriptRoot "verdict.ps1") -Comments $comments -Kind $v[1] -Shas @($pr.headRefOid)
            $pr | Add-Member $v[0] $(if ($value) { $value } else { "pending" }) -Force
        }
    }
    $merged = @(Get-RestPages "repos/{owner}/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page=100" 1 | Where-Object { $_.merged_at } | Select-Object -First 10 | ForEach-Object {
            [pscustomobject]@{ number = $_.number; title = $_.title; mergedAt = $_.merged_at; url = $_.html_url }
        })
    $allIssues = @(Get-RestPages "repos/{owner}/{repo}/issues?state=all&per_page=100" 3 | Where-Object { -not $_.pull_request } | Select-Object -First 300 | ForEach-Object {
            [pscustomobject]@{ number = $_.number; title = $_.title; state = ([string]$_.state).ToUpper(); labels = @($_.labels); milestone = $_.milestone; url = $_.html_url }
        })
    $milestones = @(Get-Rest "repos/{owner}/{repo}/milestones?state=all&per_page=100")
}
catch {
    Write-Stale ([string]$_.Exception.Message)
    exit 0
}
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
        ci       = & (Join-Path $PSScriptRoot "ci-colour.ps1") -Checks $pr.statusCheckRollup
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
$inbox = Join-Path $state "inbox"
$unread = @(Get-ChildItem $inbox -Filter *.msg -ErrorAction SilentlyContinue | Sort-Object Name)
$lastRead = Get-ChildItem (Join-Path $inbox "done") -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
if ($leadState -eq "idle" -and $unread -and ((Get-Date) - $unread[0].LastWriteTime).TotalMinutes -gt 30) { $leadState = "stalled"; $leadNote = "Not reading its inbox: $($unread.Count) unread since " + $unread[0].LastWriteTime.ToString("yyyy-MM-dd HH:mm") }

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
    lead     = [pscustomobject]@{ state = $leadState; note = $leadNote; lastRead = $(if ($lastRead) { $lastRead.LastWriteTime.ToString("o") } else { "" }); runs = @($leadRuns | Select-Object -Last 8) }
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

$js = "window.renderPanel(" + ($data | ConvertTo-Json -Depth 8 -Compress) + ");"
$tmp = Join-Path $state "panel-data.js.tmp"
[IO.File]::WriteAllText($tmp, $js, $utf8)
Move-Item -Force $tmp (Join-Path $state "panel-data.js")
Copy-Item -Force (Join-Path $PSScriptRoot "panel.html") (Join-Path $state "panel.html")

& (Join-Path $PSScriptRoot "write-handoff.ps1") -Data $data -Issues $issues -NotesPath (Join-Path $state "handoff-notes.md") -OutPath (Join-Path $repo "HANDOFF.md")

$progress = & (Join-Path $PSScriptRoot "get-progress.ps1") -EvidenceDir (Join-Path $state "evidence")
$board = & (Join-Path $PSScriptRoot "get-board.ps1")
if ($board.error -and -not $board.columns) {
    try {
        $last = (Get-Content (Join-Path $state "status.json") -Raw -Encoding utf8 -ErrorAction Stop | ConvertFrom-Json).board
        if ($last.columns) {
            $age = ""
            if ($last.read_at) { try { $age = " from " + ([DateTimeOffset]$last.read_at).ToLocalTime().ToString("yyyy-MM-dd HH':'mm", [Globalization.CultureInfo]::InvariantCulture) } catch { Write-Verbose "bad read_at: $_" } }
            $board = [pscustomobject]@{ columns = @($last.columns); error = "$($board.error), showing the last good board$age"; read_at = $last.read_at }
        }
    }
    catch { Write-Verbose "no earlier board: $_" }
}
$status = & (Join-Path $PSScriptRoot "status-snapshot.ps1") -Data $data -Issues $issues -Prs $prs -Milestones $milestones -Usage $usage -AllIssues $allIssues -PlanPath (Join-Path $repo "docs/plan.md") -Progress $progress -Board $board
$tmp = Join-Path $state "status.json.tmp"
[IO.File]::WriteAllText($tmp, ($status | ConvertTo-Json -Depth 8 -Compress), $utf8)
Move-Item -Force $tmp (Join-Path $state "status.json")

[IO.File]::WriteAllText((Join-Path $state "panel-last-good.txt"), $data.updated, $utf8)
