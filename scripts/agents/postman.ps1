param([string]$StateDir = (Join-Path $env:LOCALAPPDATA "moonlight-control"), [int]$WslTimeoutSec = 30, [int]$DeadlineSec = 480, [int]$PrListLimit = 20)
Set-Location (Split-Path (Split-Path $PSScriptRoot))
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$inbox = Join-Path $StateDir "inbox"
New-Item -ItemType Directory -Force $inbox | Out-Null
& (Join-Path $PSScriptRoot "deadline.ps1") -Seconds $DeadlineSec -Inbox $inbox
$dbFile = Join-Path $StateDir "postman.json"
$db = if (Test-Path $dbFile) { Get-Content $dbFile -Raw | ConvertFrom-Json } else { [pscustomobject]@{} }
foreach ($key in "issues", "openPrs", "pausedUntil", "limited", "auditedWindow", "needsHuman", "finished", "wslDown", "boardDown", "boardSig", "answered", "rotated", "logins", "pauseNote") {
    if (-not ($db.PSObject.Properties.Name -contains $key)) { $db | Add-Member $key $null }
}
if (-not $db.issues) { $db.issues = [pscustomobject]@{} }
$now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()

function Send-Message($agent, $ref, $result, $reason, $link) {
    $name = "{0}-{1}.msg" -f (Get-Date -Format "yyyyMMdd-HHmmss-fff"), ($ref -replace '[^0-9A-Za-z]', '')
    Set-Content (Join-Path $inbox $name) "$agent | $ref | $result | $reason | $link"
}

function Find-IssueState($n) {
    $s = $db.issues.PSObject.Properties["$n"]
    if ($s) { return $s.Value }
    [pscustomobject]@{ rung = 0; crashes = 0; handledHead = "" }
}

function Get-IssueState($n, $s = (Find-IssueState $n)) {
    if (-not $db.issues.PSObject.Properties["$n"]) { $db.issues.PSObject.Properties.Add([psnoteproperty]::new("$n", $s)) }
    $s
}

$escalation = Join-Path $PSScriptRoot "escalation.ps1"

function Set-IssueState($s, $changes) {
    foreach ($p in $changes.PSObject.Properties) { $s | Add-Member $p.Name $p.Value -Force }
}

function Invoke-Rerun($pr, $workflow) {
    $run = gh run list --commit $pr.headRefOid --workflow $workflow --limit 1 --json databaseId | ConvertFrom-Json | ForEach-Object { $_ }
    if ($run) { gh run rerun $run.databaseId | Out-Null }
}

function Invoke-Action($a, $n, $pr, $facts) {
    $link = if ($pr) { $pr.url } else { "" }
    switch ($a.do) {
        "message" { Send-Message "postman" $a.ref $a.result $a.reason $link }
        "start-builder" {
            $target = @{ Issue = $n -replace '^ml'; Round = $a.round }
            if ("$n" -match '^ml') { $target.Repo = "Mascotte33/Moonlight" }
            $target.Login = Get-LaunchLogin
            if (-not $target.Login) {
                $db.limited = @(@($db.limited) + "$n" | Where-Object { $_ } | Select-Object -Unique)
                Set-IssueState (Get-IssueState $n) ([pscustomobject]@{ heldRound = $a.round })
                return
            }
            & (Join-Path $PSScriptRoot "start-builder.ps1") @target
        }
        "followup" { $py = @(Get-Command python, python3 -CommandType Application -ErrorAction SilentlyContinue)[0].Source; $out = & $py (Join-Path $PSScriptRoot "followup-issue.py") $pr.number $pr.headRefOid 2>&1; if ($LASTEXITCODE -ne 0) { $out | ForEach-Object { Add-Content (Join-Path $StateDir "followup.log") "$(Get-Date -Format o) PR #$($pr.number) $_" }; Send-Message "postman" "PR #$($pr.number)" "FAILED" "follow-up issue not created" $pr.url } }
        "merge" { & (Join-Path (Split-Path $PSScriptRoot) "ci/merge-pr.ps1") -Pr $pr.number -Head $pr.headRefOid | Out-Null }
        "update-branch" { gh api -X PUT "repos/{owner}/{repo}/pulls/$($pr.number)/update-branch" | Out-Null; $facts.updated = $LASTEXITCODE -eq 0 }
        "rerun-tester" { Invoke-Rerun $pr "ci.yml" }
        "rerun-ci" { Invoke-Rerun $pr "ci.yml" }
    }
}

$gate = @{ mainUntil = 0; token = $null; asked = $false; answer = $null }

function Get-LaunchLogin { & (Join-Path $PSScriptRoot "launch-login.ps1") -State $db -Gate $gate -Now $now -Send ${function:Send-Message} -TimeoutSec $WslTimeoutSec }

function Get-Token { & (Join-Path $PSScriptRoot "fallback-token.ps1") -State $db -Gate $gate -TimeoutSec $WslTimeoutSec }

function Set-Pause {
    $both = (Get-Token) -and $db.logins.fallback -gt $now
    $end = if ($both) { [Math]::Min([long]$gate.mainUntil, [long]$db.logins.fallback) } else { [long]$gate.mainUntil }
    $known = $db.pausedUntil -gt $now -or ($both -and $db.logins.quiet)
    $db.pausedUntil = $end
    if ($known) { return }
    $until = [DateTimeOffset]::FromUnixTimeSeconds($end).LocalDateTime
    $why = if ($both -and $db.logins.unread) { "main login limited, fallback could not be checked" } elseif ($both) { "both logins are limited" } else { "builder hit the usage limit" }
    $db.pauseNote = "$why, nothing starts until $until"
}

function Save-Db { $db | ConvertTo-Json -Depth 6 | Set-Content $dbFile }

function Send-PauseNote {
    if (-not $db.pauseNote) { return }
    if ($db.pausedUntil -gt $now) { Send-Message "postman" "usage" "PAUSED" $db.pauseNote "" }
    $db.pauseNote = $null
    Save-Db
}

function Suspend-Starts { Set-Pause; Send-PauseNote; Save-Db }

Send-PauseNote

& (Join-Path $PSScriptRoot "update-checkout.ps1") -State $db -Send ${function:Send-Message}
& (Join-Path $PSScriptRoot "ci-runner-switch.ps1") -State $db -Send ${function:Send-Message}
try { & (Join-Path $PSScriptRoot "ensure-agent-tasks.ps1") *>&1 | ForEach-Object { Add-Content (Join-Path $StateDir "ensure.log") "$(Get-Date -Format o) $_" } }
catch { Add-Content (Join-Path $StateDir "ensure.log") "$(Get-Date -Format o) $_" }

function Stop-WslDown($call) {
    if (-not $db.wslDown) {
        $db.wslDown = $true
        Send-Message "postman" "wsl" "FAILED" "$($call.reason); no dispatch, merges or verdict handling until WSL answers" ""
    }
    Save-Db
    exit 1
}

$wsl = Join-Path $PSScriptRoot "invoke-wsl.ps1"
$usageCall = & $wsl ((Get-Content (Join-Path $PSScriptRoot "read-usage.sh") -Raw).Trim()) $WslTimeoutSec
if (-not $usageCall.ok) { Stop-WslDown $usageCall }
$usage = & (Join-Path $PSScriptRoot "usage.ps1") -Lines $usageCall.lines
$rejected = $usage -and $usage.status -eq "rejected" -and $usage.resetsAt -gt $now
$gate.mainUntil = (@($(if ($rejected) { $usage.resetsAt }), $db.logins.main, $db.pausedUntil, 0) | Where-Object { $null -ne $_ } | Measure-Object -Maximum).Maximum
$mainLimited = $gate.mainUntil -gt $now
if ($mainLimited -and (Get-Token)) {
    $db.logins.main = [long]$gate.mainUntil
    if ($db.logins.fallback -gt $now) { Suspend-Starts; exit 0 }
    $db.pausedUntil = $null
}
elseif ($rejected) {
    if ($db.pausedUntil -ne $usage.resetsAt) {
        $db.pausedUntil = $usage.resetsAt
        $until = [DateTimeOffset]::FromUnixTimeSeconds($usage.resetsAt).LocalDateTime
        Send-Message "postman" "usage" "PAUSED" "$($usage.rateLimitType) limit reached, nothing starts until $until" ""
    }
    Save-Db
    exit 0
}
elseif ($mainLimited) { Suspend-Starts; exit 0 }
elseif ($db.logins) { $db.logins.main = 0; $db.logins.told = $false }

$runningCall = & $wsl "pgrep -af 'claude -p.*--agent builder' | grep -o 'issue \(Moonlight\)\?#[0-9]\+' | sed 's/issue Moonlight#/ml/; s/issue #//' | sort -u" $WslTimeoutSec
if (-not $runningCall.ok) { Stop-WslDown $runningCall }
$exitsCall = & $wsl ((Get-Content (Join-Path $PSScriptRoot "read-exits.sh") -Raw).Trim()) $WslTimeoutSec
if (-not $exitsCall.ok) { Stop-WslDown $exitsCall }
$exits = @($exitsCall.lines | Where-Object { $_ -match '^(ml)?\d+ -?\d+( limit:\d*( fallback)?| refused:\d+)?$' })
$db.wslDown = $false
& (Join-Path $PSScriptRoot "lead-rotate.ps1") -State $db -Send ${function:Send-Message} -TimeoutSec $WslTimeoutSec
$running = @($runningCall.lines | Where-Object { $_ -match '^(ml)?\d+$' })
$finished = @()
$before = @{ issues = ($db.issues | ConvertTo-Json -Depth 6 | ConvertFrom-Json); finished = @($db.finished); limited = $db.limited; pausedUntil = $db.pausedUntil }
$restarts = @()
$limited = @()
$until = @{ main = 0; fallback = 0; refused = 0 }
foreach ($e in $exits | Where-Object { $_ }) {
    $n, $code, $limit, $login = $e -split " "
    if ($limit) {
        $limited += $n
        $at = $limit -replace '\D'
        $key = if ($limit -match '^refused') { "refused" } elseif ($login) { $login } else { "main" }
        $until[$key] = [Math]::Max($until[$key], $(if ($at) { [long]$at } else { $now + 3600 }))
        continue
    }
    $s = Get-IssueState $n
    $d = & $escalation -ExitCode $code -State $s -Issue $n
    Set-IssueState $s $d.set
    if ($d.actions.do -contains "finished") { $finished += $n; continue }
    $restarts += [pscustomobject]@{ n = $n; actions = $d.actions }
    $running += "$n"
}
$db.limited = @(@($db.limited) + $limited | Where-Object { $_ } | Select-Object -Unique)
$gate.mainUntil = [Math]::Max([long]$gate.mainUntil, $until.main)
if ($until.fallback -gt $now -or $until.refused) {
    $token = Get-Token
    if ($token -and $until.fallback -gt $db.logins.fallback) { $db.logins.fallback = $until.fallback; $db.logins.quiet = $false; $db.logins | Add-Member unread $false -Force }
    if ($token -and $token -le $until.refused) { & (Join-Path $PSScriptRoot "refuse-token.ps1") -State $db -Token $token -Send ${function:Send-Message} }
}
$waiting = @($db.limited).Count -or @($restarts | Where-Object { $_.actions.do -contains "start-builder" }).Count
$paused = $waiting -and -not (Get-LaunchLogin)
if ($paused) {
    foreach ($r in $restarts) {
        if ($r.actions.do -contains "start-builder") { $db.limited = @(@($db.limited) + $r.n | Select-Object -Unique) }
        $r.actions = @($r.actions | Where-Object { $_.do -ne "start-builder" })
    }
    Set-Pause
}
else {
    foreach ($n in $db.limited) {
        $s = Find-IssueState $n
        $round = if ($null -ne $s.heldRound) { [int]$s.heldRound } else { [Math]::Min([int]$s.rung, 2) }
        if ($null -ne $s.heldRound) { $s.heldRound = $null }
        $restarts += [pscustomobject]@{ n = $n; actions = @([pscustomobject]@{ do = "start-builder"; round = $round }) }
        $running += "$n"
    }
    $db.limited = $null
}
$db.finished = @(@($db.finished) + $finished | Where-Object { $_ } | Select-Object -Unique)
Save-Db
if ($exits.Count) {
    $removeCall = & $wsl ("rm -f " + (@($exits | ForEach-Object { '~/mlc-builder-' + ($_ -split " ")[0] + '.exit.taken' }) -join " ")) $WslTimeoutSec
    if (-not $removeCall.ok) { $db.issues = $before.issues; $db.finished = $before.finished; $db.limited = $before.limited; $db.pausedUntil = $before.pausedUntil; $db.pauseNote = $null; Stop-WslDown $removeCall }
}
foreach ($r in $restarts) { foreach ($a in $r.actions) { Invoke-Action $a $r.n $null @{} } }
if ($paused) {
    Send-PauseNote
    exit 0
}
& (Join-Path $PSScriptRoot "dispatch.ps1") -Running $running -Send ${function:Send-Message} -GetLogin ${function:Get-LaunchLogin}

$prsJson = & (Join-Path $PSScriptRoot "get-open-prs.ps1") -Limit $PrListLimit
if ($LASTEXITCODE -ne 0) { Save-Db; exit 1 }
$prs = @(($prsJson -join "`n") | ConvertFrom-Json | ForEach-Object { $_ })
& (Join-Path $PSScriptRoot "board-sync.ps1") -Db $db -Prs $prs -Running $running -PrListLimit $PrListLimit -Send ${function:Send-Message}
& (Join-Path $PSScriptRoot "ready-close-out.ps1") -Db $db -Prs $prs -Send ${function:Send-Message}
$otherExits = & (Join-Path $PSScriptRoot "other-repo-exits.ps1") -Finished @($db.finished | Where-Object { $_ -match '^ml' }) -Send ${function:Send-Message}
foreach ($n in $otherExits.done) { $db.issues.PSObject.Properties.Remove($n) }
$finishedNow = @($db.finished | Where-Object { $_ -and $_ -notmatch '^ml' })
$issueCheck = & (Join-Path $PSScriptRoot "done-issues.ps1") -Finished $finishedNow
$later = @($otherExits.later)
foreach ($n in $finishedNow) {
    $own = @($prs | Where-Object { $_.headRefName -match "^claude/issue-$n(\D|$)" })[0]
    $stalled = -not $own -or $own.isDraft
    if ($stalled -and $issueCheck.done -contains $n) { continue }
    if ($stalled -and $issueCheck.unknown -contains $n) { $later += $n; continue }
    if (-not $own) { Send-Message "postman" "issue #$n" "STALLED" "builder exited without a PR" "" }
    elseif ($own.isDraft) { Send-Message "postman" "issue #$n" "STALLED" "builder exited, PR #$($own.number) is still a draft" $own.url }
    else { Send-Message "builder" "issue #$n" "READY" "builder finished, PR #$($own.number) waits for CI and verdicts" $own.url }
}
$db.finished = $later
foreach ($pr in $prs) {
    if ($pr.isDraft) { continue }
    $headAt = [DateTime]$pr.commits[-1].committedDate
    $all = @(& (Join-Path $PSScriptRoot "flatten-pages.ps1") -Json ((gh api --paginate --slurp "repos/{owner}/{repo}/issues/$($pr.number)/comments") -join "`n"))
    $review = & (Join-Path $PSScriptRoot "verdict.ps1") -Comments $all -Kind review -Shas @($pr.headRefOid)
    $test = & (Join-Path $PSScriptRoot "verdict.ps1") -Comments $all -Kind test -Shas @($pr.headRefOid)
    $fromBuilder = $pr.headRefName -match '^claude/issue-(\d+)(\D|$)'
    $n = if ($fromBuilder) { $Matches[1] } else { "pr$($pr.number)" }
    $s = Find-IssueState $n
    $view = [pscustomobject]@{
        number    = $pr.number
        head      = $pr.headRefOid
        draft     = $false
        labels    = @($pr.labels | ForEach-Object { $_.name })
        mergeable = $pr.mergeable
        checks    = @($pr.statusCheckRollup)
        review    = $review
        test      = $test
        headAt    = ([DateTimeOffset]$headAt.ToUniversalTime()).ToUnixTimeSeconds()
    }
    $facts = @{}
    $rounds = 0
    do {
        $rounds++
        $d = & $escalation -Pr $view -State $s -Issue $n -FromBuilder:$fromBuilder -Running:($running -contains $n) -Facts $facts -Now $now
        if ($d.actions.do -notcontains "merge") { $s = Get-IssueState $n $s }
        Set-IssueState $s $d.set
        foreach ($a in $d.actions) { Invoke-Action $a $n $pr $facts }
        switch ($d.need) {
            "behind" { $facts.behind = "$(gh api "repos/{owner}/{repo}/compare/main...$($pr.headRefOid)" --jq .behind_by)" }
            "aiRuns" { $facts.aiRuns = @(& (Join-Path $PSScriptRoot "get-ai-runs.ps1") -Head $pr.headRefOid) }
        }
    } while ($d.need -and $rounds -lt 8)
    if ($d.need -and $s.cappedHead -ne $pr.headRefOid) {
        $s = Get-IssueState $n $s
        Set-IssueState $s ([pscustomobject]@{ cappedHead = $pr.headRefOid })
        Send-Message "postman" "PR #$($pr.number)" "STALLED" "decision loop hit $rounds rounds, still needs $($d.need)" $pr.url
    }
}

$openNow = @($prs | ForEach-Object { $_.number })
foreach ($gone in @($db.openPrs | Where-Object { $_ -and $openNow -notcontains $_ })) {
    $raw = gh api "repos/{owner}/{repo}/pulls/$gone"
    $p = if ($LASTEXITCODE -eq 0) { ($raw -join "`n") | ConvertFrom-Json }
    if ($LASTEXITCODE -ne 0 -or -not $p.state -or $p.state -eq "open") { $openNow += $gone; continue }
    $state = if ($p.merged) { "merged" } else { "closed" }
    $result = if ($p.merged) { "DONE" } else { "FAILED" }
    Send-Message "postman" "PR #$gone" $result "${state}: $($p.title)" $p.html_url
    if ($p.head.ref -match '^claude/issue-(\d+)(\D|$)') { $db.issues.PSObject.Properties.Remove($Matches[1]) }
}
$db.openPrs = $openNow

$heldRaw = gh api --paginate --slurp "repos/{owner}/{repo}/issues?labels=needs-human&state=open&per_page=100"
if ($LASTEXITCODE -eq 0) {
    $heldIssues = @(& (Join-Path $PSScriptRoot "flatten-pages.ps1") -Json ($heldRaw -join "`n") | Where-Object { -not $_.pull_request } | ForEach-Object { [pscustomobject]@{ number = $_.number; title = $_.title; url = $_.html_url } })
    $asks = @($prs | Where-Object { $_.labels.name -contains "needs-human" } | ForEach-Object {
            $c = @($_.comments | Where-Object { $_.body -match "needs-human" })[-1]; $why = if ($c) { ($c.body -split "`n")[0] } else { $_.title }; if ($why.Length -gt 200) { $why = $why.Substring(0, 200) }
            [pscustomobject]@{ key = "pr$($_.number)"; n = $_.number; ref = "PR #$($_.number)"; why = $why; url = $_.url }
        }) + @($heldIssues | ForEach-Object { [pscustomobject]@{ key = "issue$($_.number)"; n = $_.number; ref = "issue #$($_.number)"; why = $_.title; url = $_.url } })
    foreach ($a in $asks | Where-Object { @($db.needsHuman) -notcontains $_.key }) {
        Send-Message "postman" $a.ref "NEEDS-HUMAN" $a.why $a.url
        & (Join-Path $PSScriptRoot "notify-user.ps1") -Title "Moonlight Control needs you: $($a.ref)" -Text $a.why -Url $a.url
    }
    $db.needsHuman = @($asks | ForEach-Object { $_.key })
    $fresh = $null -eq $db.answered
    $seen = [pscustomobject]@{}
    foreach ($a in $asks) {
        $raw = gh api --paginate --slurp "repos/{owner}/{repo}/issues/$($a.n)/comments?per_page=100"
        $last = if ($db.answered) { $db.answered.PSObject.Properties[$a.key] }
        if ($LASTEXITCODE -ne 0) { if ($last) { $seen | Add-Member $a.key $last.Value }; continue }
        $comments = @(& (Join-Path $PSScriptRoot "flatten-pages.ps1") -Json ($raw -join "`n") | Where-Object { $_.id } | Sort-Object { [long]$_.id })
        $top = if ($comments) { [long]$comments[-1].id } else { 0 }
        if ($last) { $from = [long]$last.Value }
        elseif ($fresh) { $from = $top }
        else {
            $events = gh api --paginate --slurp "repos/{owner}/{repo}/issues/$($a.n)/events?per_page=100"
            if ($LASTEXITCODE -ne 0) { continue }
            $labeled = @(& (Join-Path $PSScriptRoot "flatten-pages.ps1") -Json ($events -join "`n") | Where-Object { $_.event -eq "labeled" -and $_.label.name -eq "needs-human" })[-1]
            $from = if ($labeled) { [long](@($comments | Where-Object { [DateTime]$_.created_at -le [DateTime]$labeled.created_at })[-1].id) } else { $top }
        }
        foreach ($c in $comments | Where-Object { [long]$_.id -gt $from -and $_.author_association -eq "OWNER" -and "$($_.body)" -notmatch '^\s*\[mlc:' }) {
            $line = ("$($c.body)" -split "`n")[0].Trim() -replace '\|', '/'
            if ($line.Length -gt 200) { $line = $line.Substring(0, 200) }
            Send-Message "owner" $a.ref "ANSWERED" $line $(if ($c.html_url) { $c.html_url } else { $a.url })
        }
        $seen | Add-Member $a.key ([Math]::Max($top, $from))
    }
    $db.answered = $seen
}

& (Join-Path $PSScriptRoot "tokens-stale.ps1") -State $db -Send ${function:Send-Message} -Now $now

if ($usage -and $usage.unifiedWindows.seven_day -and $gate.mainUntil -le $now) {
    $week = $usage.unifiedWindows.seven_day
    $left = $week.resetsAt - $now
    if ($left -gt 0 -and $left -lt 86400 -and $db.auditedWindow -ne $week.resetsAt) {
        $db.auditedWindow = $week.resetsAt
        if ($week.utilization -lt 0.8) {
            & (Join-Path $PSScriptRoot "start-auditor.ps1")
        } else {
            Send-Message "postman" "auditor" "SKIPPED" ("weekly usage {0:P0}, auditor skipped this week" -f $week.utilization) ""
        }
    }
}
Save-Db
