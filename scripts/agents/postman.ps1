param([string]$StateDir = (Join-Path $env:LOCALAPPDATA "moonlight-control"), [int]$WslTimeoutSec = 30)
Set-Location (Split-Path (Split-Path $PSScriptRoot))
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$inbox = Join-Path $StateDir "inbox"
New-Item -ItemType Directory -Force $inbox | Out-Null
$dbFile = Join-Path $StateDir "postman.json"
$db = if (Test-Path $dbFile) { Get-Content $dbFile -Raw | ConvertFrom-Json } else { [pscustomobject]@{} }
foreach ($key in "issues", "openPrs", "pausedUntil", "auditedWindow", "needsHuman", "finished", "wslDown", "boardDown", "boardSig") {
    if (-not ($db.PSObject.Properties.Name -contains $key)) { $db | Add-Member $key $null }
}
if (-not $db.issues) { $db.issues = [pscustomobject]@{} }
$now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()

function Send-Message($agent, $ref, $result, $reason, $link) {
    $name = "{0}-{1}.msg" -f (Get-Date -Format "yyyyMMdd-HHmmss-fff"), ($ref -replace '[^0-9A-Za-z]', '')
    Set-Content (Join-Path $inbox $name) "$agent | $ref | $result | $reason | $link"
}

function Get-IssueState($n) {
    $s = $db.issues.PSObject.Properties["$n"]
    if ($s) { return $s.Value }
    $v = [pscustomobject]@{ rung = 0; crashes = 0; handledHead = "" }
    $db.issues | Add-Member "$n" $v
    $v
}

function Start-Rung($n, $s, $why, $link) {
    $s.rung++
    if ($s.rung -le 2) { & (Join-Path $PSScriptRoot "start-builder.ps1") -Issue $n -Round $s.rung; return }
    $ask = if ($s.rung -eq 3) { "rung 3: split the issue into smaller ones and close the PR" } else { "rung 4: label blocked, write a lesson, continue the plan" }
    Send-Message "postman" "issue #$n" "FAILED" "$why; $ask" $link
}

function Save-Db { $db | ConvertTo-Json -Depth 6 | Set-Content $dbFile }

& (Join-Path $PSScriptRoot "update-checkout.ps1") -State $db -Send ${function:Send-Message}
& (Join-Path $PSScriptRoot "ci-runner-switch.ps1") -State $db -Send ${function:Send-Message}

function Stop-WslDown($call) {
    if (-not $db.wslDown) {
        $db.wslDown = $true
        Send-Message "postman" "wsl" "FAILED" "$($call.reason); no dispatch, merges or verdict handling until WSL answers" ""
    }
    Save-Db
    exit 1
}

$wsl = Join-Path $PSScriptRoot "invoke-wsl.ps1"
$usageCall = & $wsl "grep -h '`"type`":`"rate_limit_event`"' ~/mlc-*.log 2>/dev/null | tail -1" $WslTimeoutSec
if (-not $usageCall.ok) { Stop-WslDown $usageCall }
$usage = & (Join-Path $PSScriptRoot "usage.ps1") -Lines $usageCall.lines
if ($usage -and $usage.status -eq "rejected" -and $usage.resetsAt -gt $now) {
    if ($db.pausedUntil -ne $usage.resetsAt) {
        $db.pausedUntil = $usage.resetsAt
        $until = [DateTimeOffset]::FromUnixTimeSeconds($usage.resetsAt).LocalDateTime
        Send-Message "postman" "usage" "PAUSED" "$($usage.rateLimitType) limit reached, nothing starts until $until" ""
    }
    Save-Db
    exit 0
}

$runningCall = & $wsl "pgrep -af 'claude -p.*--agent builder' | grep -o 'issue #[0-9]\+' | grep -o '[0-9]\+' | sort -u" $WslTimeoutSec
if (-not $runningCall.ok) { Stop-WslDown $runningCall }
$exitsCall = & $wsl ((Get-Content (Join-Path $PSScriptRoot "read-exits.sh") -Raw).Trim()) $WslTimeoutSec
if (-not $exitsCall.ok) { Stop-WslDown $exitsCall }
$exits = @($exitsCall.lines | Where-Object { $_ -match '^\d+ -?\d+$' })
$db.wslDown = $false
$running = @($runningCall.lines | Where-Object { $_ -match '^\d+$' })
$finished = @()
$before = @{ issues = ($db.issues | ConvertTo-Json -Depth 6 | ConvertFrom-Json); finished = @($db.finished) }
$restarts = @()
foreach ($e in $exits | Where-Object { $_ }) {
    $n, $code = $e -split " "
    $s = Get-IssueState $n
    if ($code -eq "0") { $s.crashes = 0; $finished += $n; continue }
    $s.crashes++
    if ($s.crashes -eq 1) { $restarts += [pscustomobject]@{ n = $n; s = $s; crashed = $false; code = $code }; $running += "$n"; continue }
    $s.crashes = 0
    $restarts += [pscustomobject]@{ n = $n; s = $s; crashed = $true; code = $code }
    $running += "$n"
}
$db.finished = @(@($db.finished) + $finished | Where-Object { $_ } | Select-Object -Unique)
Save-Db
if ($exits.Count) {
    $removeCall = & $wsl ("rm -f " + (@($exits | ForEach-Object { '~/mlc-builder-' + ($_ -split " ")[0] + '.exit.taken' }) -join " ")) $WslTimeoutSec
    if (-not $removeCall.ok) { $db.issues = $before.issues; $db.finished = $before.finished; Stop-WslDown $removeCall }
}
foreach ($r in $restarts) {
    if ($r.crashed) { Start-Rung $r.n $r.s "builder crashed twice (exit $($r.code))" "" }
    else { & (Join-Path $PSScriptRoot "start-builder.ps1") -Issue $r.n -Round ([Math]::Min($r.s.rung, 2)) }
}
& (Join-Path $PSScriptRoot "dispatch.ps1") -Running $running -Send ${function:Send-Message}

$prsJson = & (Join-Path $PSScriptRoot "get-open-prs.ps1")
if ($LASTEXITCODE -ne 0) { Save-Db; exit 1 }
$prs = @(($prsJson -join "`n") | ConvertFrom-Json | ForEach-Object { $_ })
& (Join-Path $PSScriptRoot "board-sync.ps1") -Db $db -Prs $prs -Running $running -Send ${function:Send-Message}
foreach ($n in $db.finished | Where-Object { $_ }) {
    $own = @($prs | Where-Object { $_.headRefName -match "^claude/issue-$n(\D|$)" })[0]
    if (-not $own) { Send-Message "postman" "issue #$n" "STALLED" "builder exited without a PR" "" }
    elseif ($own.isDraft) { Send-Message "postman" "issue #$n" "STALLED" "builder exited, PR #$($own.number) is still a draft" $own.url }
    else { Send-Message "builder" "issue #$n" "READY" "builder finished, PR #$($own.number) waits for CI and verdicts" $own.url }
}
$db.finished = @()
foreach ($pr in $prs) {
    if ($pr.isDraft) { continue }
    $last = $pr.commits.Count - 1
    while ($last -gt 0 -and $pr.commits[$last].authors.login -like "*[[]bot]") { $last-- }
    $headAt = [DateTime]$pr.commits[$last].committedDate
    $headShas = @($pr.commits[$last..($pr.commits.Count - 1)] | ForEach-Object { $_.oid })
    [array]::Reverse($headShas)
    $fresh = @(& (Join-Path $PSScriptRoot "flatten-pages.ps1") -Json ((gh api --paginate --slurp "repos/{owner}/{repo}/issues/$($pr.number)/comments") -join "`n") | Where-Object { [DateTime]$_.created_at -gt $headAt })
    $review = & (Join-Path $PSScriptRoot "verdict.ps1") -Comments $fresh -Kind review -Shas $headShas
    $test = & (Join-Path $PSScriptRoot "verdict.ps1") -Comments $fresh -Kind test -Shas $headShas
    $checks = @($pr.statusCheckRollup)
    $ciRed = @($checks | Where-Object { $_.conclusion -in "FAILURE", "TIMED_OUT", "CANCELLED" }).Count -gt 0
    $ciGreen = $checks.Count -gt 0 -and @($checks | Where-Object { $_.conclusion -ne "SUCCESS" -and $_.conclusion -ne "SKIPPED" -and $_.conclusion -ne "NEUTRAL" }).Count -eq 0
    $red = $ciRed -or $pr.mergeable -eq "CONFLICTING" -or $review -eq "CHANGES-REQUESTED" -or $test -eq "FAIL"
    $green = $ciGreen -and $pr.mergeable -ne "CONFLICTING" -and $review -eq "APPROVE" -and $test -in "PASS", "SKIPPED"
    if ($green -and $pr.labels.name -notcontains "needs-human") {
        gh api -X PUT "repos/{owner}/{repo}/pulls/$($pr.number)/merge" -f merge_method=squash | Out-Null
        if ($LASTEXITCODE -eq 0) { gh api -X DELETE "repos/{owner}/{repo}/git/refs/heads/$($pr.headRefName)" | Out-Null }
        continue
    }
    $fromBuilder = $pr.headRefName -match '^claude/issue-(\d+)(\D|$)'
    $n = if ($fromBuilder) { $Matches[1] } else { "pr$($pr.number)" }
    $s = Get-IssueState $n
    if ("INVALID" -in $review, $test) {
        if ($s.invalidHead -ne $pr.headRefOid) {
            $s | Add-Member invalidHead $pr.headRefOid -Force
            Send-Message "postman" "PR #$($pr.number)" "STALLED" "a verdict comment has a value verdict.py does not allow" $pr.url
        }
        continue
    }
    $waiting = @($checks | Where-Object { -not $_.conclusion }).Count -gt 0 -or ($ciGreen -and (-not $review -or -not $test))
    if ($pr.mergeable -ne "CONFLICTING" -and -not $waiting -and $running -notcontains $n -and $s.updatedHead -ne $pr.headRefOid) {
        $behind = "$(gh api "repos/{owner}/{repo}/compare/main...$($pr.headRefOid)" --jq .behind_by)".Trim()
        if ($behind -match '^\d+$' -and [int]$behind -gt 0) {
            $s | Add-Member updatedHead $pr.headRefOid -Force
            gh api -X PUT "repos/{owner}/{repo}/pulls/$($pr.number)/update-branch" | Out-Null
            if ($LASTEXITCODE -eq 0) { continue }
        }
    }
    if (-not $red) {
        if ($test -eq "INFRA") {
            if ($s.infraHead -ne $pr.headRefOid -or -not $s.infraAt) {
                $s | Add-Member infraHead $pr.headRefOid -Force
                $s | Add-Member infraAt $now -Force
                $tester = gh run list --commit $pr.headRefOid --workflow functional-test.yml --limit 1 --json databaseId | ConvertFrom-Json | ForEach-Object { $_ }
                if ($tester) { gh run rerun $tester.databaseId | Out-Null }
            }
            elseif ($now - $s.infraAt -gt 1800 -and $s.rerunHead -ne $pr.headRefOid) {
                $s | Add-Member rerunHead $pr.headRefOid -Force
                Send-Message "postman" "PR #$($pr.number)" "STALLED" "tester rerun gave no verdict 30 min later" $pr.url
            }
            continue
        }
        $old = ([DateTime]::UtcNow - $headAt.ToUniversalTime()).TotalMinutes -gt 30
        if (-not $old -and $ciGreen -and (-not $review -or -not $test)) {
            $ai = @("functional-test.yml", "review.yml" | ForEach-Object { gh run list --commit $pr.headRefOid --workflow $_ --limit 1 --json status | ConvertFrom-Json | ForEach-Object { $_ } })
            $old = $ai.Count -eq 2 -and @($ai | Where-Object { $_.status -ne "completed" }).Count -eq 0
        }
        $stalled = $ciGreen -and (-not $review -or -not $test) -and $old
        if ($stalled -and $s.rerunHead -ne $pr.headRefOid) {
            $s | Add-Member rerunHead $pr.headRefOid -Force
            $ci = gh run list --commit $pr.headRefOid --workflow ci.yml --limit 1 --json databaseId | ConvertFrom-Json | ForEach-Object { $_ }
            if ($ci) { gh run rerun $ci.databaseId | Out-Null }
            Send-Message "postman" "PR #$($pr.number)" "STALLED" "CI green but no verdict 30 min after the head, CI rerun" $pr.url
        }
        if ($checks.Count -eq 0 -and $old -and $s.noCiHead -ne $pr.headRefOid) {
            $s | Add-Member noCiHead $pr.headRefOid -Force
            Send-Message "postman" "PR #$($pr.number)" "STALLED" "no CI run 30 min after the head" $pr.url
        }
        continue
    }
    if ($running -contains $n -or $s.handledHead -eq $pr.headRefOid) { continue }
    $s.handledHead = $pr.headRefOid
    $why = @(if ($ciRed) { "CI red" }; if ($pr.mergeable -eq "CONFLICTING") { "merge conflict" }; if ($review -eq "CHANGES-REQUESTED") { "REVIEW: CHANGES-REQUESTED" }; if ($test -eq "FAIL") { "FUNCTIONAL-TEST: FAIL" }) -join ", "
    if ($fromBuilder -and $why -eq "merge conflict") { & (Join-Path $PSScriptRoot "start-builder.ps1") -Issue $n -Round 3 }
    elseif ($fromBuilder) { Start-Rung $n $s $why $pr.url } else { Send-Message "postman" "PR #$($pr.number)" "FAILED" "$why; your branch, fix it yourself" $pr.url }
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
            [pscustomobject]@{ key = "pr$($_.number)"; ref = "PR #$($_.number)"; why = $why; url = $_.url }
        }) + @($heldIssues | ForEach-Object { [pscustomobject]@{ key = "issue$($_.number)"; ref = "issue #$($_.number)"; why = $_.title; url = $_.url } })
    foreach ($a in $asks | Where-Object { @($db.needsHuman) -notcontains $_.key }) {
        Send-Message "postman" $a.ref "NEEDS-HUMAN" $a.why $a.url
        & (Join-Path $PSScriptRoot "notify-user.ps1") -Title "Moonlight Control needs you: $($a.ref)" -Text $a.why -Url $a.url
    }
    $db.needsHuman = @($asks | ForEach-Object { $_.key })
}

if ($usage -and $usage.unifiedWindows.seven_day) {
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
