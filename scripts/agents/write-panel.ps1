$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$state = Join-Path $env:LOCALAPPDATA "moonlight-control"
New-Item -ItemType Directory -Force $state | Out-Null
$out = Join-Path $state "panel.html"
Set-Location $repo

function Enc($s) { [Net.WebUtility]::HtmlEncode([string]$s) }
function Ago($t) {
    if (-not $t) { return "" }
    $m = [int]((Get-Date) - [datetime]$t).TotalMinutes
    if ($m -lt 1) { "just now" } elseif ($m -lt 90) { "$m min ago" } else { "$([int]($m / 60)) h ago" }
}
function Verdict($comments, $tag) {
    $hit = $comments | Where-Object { $_.body -match "$tag\s*:\s*([A-Z-]+)" } | Select-Object -Last 1
    if ($hit -and $hit.body -match "$tag\s*:\s*([A-Z-]+)") { $Matches[1] } else { "pending" }
}
function Ci($rollup) {
    if (-not $rollup) { return "none" }
    if ($rollup | Where-Object { $_.conclusion -in "FAILURE", "CANCELLED", "TIMED_OUT" }) { return "red" }
    if ($rollup | Where-Object { $_.status -ne "COMPLETED" }) { return "running" }
    "green"
}

$issues = gh issue list --state open --limit 100 --json number,title,labels,milestone | ConvertFrom-Json
$prs = gh pr list --state open --limit 50 --json number,title,isDraft,headRefName,updatedAt,statusCheckRollup,comments,labels,url | ConvertFrom-Json
$milestones = gh api "repos/{owner}/{repo}/milestones?state=all" | ConvertFrom-Json
$running = @(wsl.exe -e bash -lc "pgrep -af 'claude -p.*--agent builder' | grep -o 'issue #[0-9]*' | grep -o '[0-9]*' | sort -u") | Where-Object { $_ -match '^\d+$' }

$lead = "idle"; $leadNote = ""
$lastLog = Get-ChildItem $state -Filter "lead-*.log" | Sort-Object LastWriteTime | Select-Object -Last 1
if (Test-Path (Join-Path $state "lead.lock")) { $lead = "working"; $leadNote = "Running now" }
elseif (Test-Path (Join-Path $state "lead-next-run.txt")) { $lead = "waiting"; $leadNote = "Usage limit, resumes " + (Get-Content (Join-Path $state "lead-next-run.txt") -Raw).Trim() }
elseif ($lastLog) { $leadNote = "Last run " + (Ago $lastLog.LastWriteTime) + ": " + ((Get-Content $lastLog.FullName -Tail 3) -join " ") }

$rows = foreach ($i in $issues | Where-Object { $_.labels.name -contains "in-progress" -or $running -contains [string]$_.number }) {
    $pr = $prs | Where-Object { $_.headRefName -eq "claude/issue-$($i.number)" } | Select-Object -First 1
    $tail = (wsl.exe -e bash -lc "tail -c 300 ~/mlc-builder-$($i.number).log 2>/dev/null") -join " "
    [pscustomobject]@{ Issue = $i; Pr = $pr; Running = $running -contains [string]$i.number; Tail = $tail }
}

$needs = @()
$needs += $issues | Where-Object { $_.labels.name -contains "needs-human" } | ForEach-Object { "Issue #$($_.number): $($_.title)" }
$needs += $prs | Where-Object { $_.labels.name -contains "needs-human" } | ForEach-Object { "PR #$($_.number): $($_.title)" }
$needs += $issues | Where-Object { $_.labels.name -contains "machine" } | ForEach-Object { "Machine task #$($_.number): $($_.title)" }

$phase = $milestones | Where-Object { $_.open_issues -gt 0 } | Sort-Object title | Select-Object -First 1
$phaseText = if ($phase) { "$($phase.title): $($phase.closed_issues) of $($phase.closed_issues + $phase.open_issues) issues done" } else { "No open phase" }

$b = [Text.StringBuilder]::new()
[void]$b.Append(@"
<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="30"><title>Agent team</title>
<style>
body{font:14px system-ui,sans-serif;margin:0;padding:16px;background:#f4f4f2;color:#1b1b1a}
@media(prefers-color-scheme:dark){body{background:#161616;color:#ececec}.card{background:#1e1e1e!important;border-color:#2e2e2e!important}.muted{color:#a3a3a3!important}}
h1{font-size:20px;margin:0 0 4px}.muted{color:#5c5c58}.card{background:#fff;border:1px solid #dcdcd8;border-radius:8px;padding:12px 16px;margin:12px 0}
.needs{border:2px solid #d99a14!important}table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:6px 8px;border-top:1px solid #8884;vertical-align:top}
.ok{color:#1d7a1d;font-weight:700}.bad{color:#c03030;font-weight:700}.run{font-weight:700}code{font-size:12px;overflow-wrap:anywhere}a{color:#2f5fd0}
</style></head><body>
<h1>Moonlight Control &middot; Agent team</h1>
<div class="muted">Updated $(Get-Date -Format "HH:mm:ss") &middot; reloads every 30 s &middot; $(Enc $phaseText)</div>
"@)
$cls = if ($needs.Count) { "card needs" } else { "card" }
[void]$b.Append("<div class='$cls'><b>Needs you</b><br>")
if ($needs.Count) { foreach ($n in $needs) { [void]$b.Append("&bull; $(Enc $n)<br>") } } else { [void]$b.Append("<span class='muted'>Nothing.</span>") }
[void]$b.Append("</div><div class='card'><b>Lead</b> <span class='run'>$lead</span><br><code>$(Enc $leadNote)</code></div>")
[void]$b.Append("<div class='card'><b>Builders</b> ($($running.Count) running of max 3)<table><tr><th>Issue</th><th>Builder</th><th>PR</th><th>CI</th><th>Tester</th><th>Reviewer</th></tr>")
foreach ($r in $rows) {
    $pr = $r.Pr
    $prCell = if ($pr) { "<a href='$($pr.url)'>#$($pr.number)</a>" + $(if ($pr.isDraft) { " draft" } else { "" }) } else { "none yet" }
    $ci = if ($pr) { Ci $pr.statusCheckRollup } else { "" }
    $ft = if ($pr) { Verdict $pr.comments "FUNCTIONAL-TEST" } else { "" }
    $rv = if ($pr) { Verdict $pr.comments "REVIEW" } else { "" }
    $builderState = if ($r.Running) { "<span class='run'>working</span>" } else { "stopped" }
    [void]$b.Append("<tr><td>#$($r.Issue.number) $(Enc $r.Issue.title)</td><td>$builderState</td><td>$prCell</td><td class='$(if ($ci -eq 'green') {'ok'} elseif ($ci -eq 'red') {'bad'})'>$ci</td><td>$ft</td><td>$rv</td></tr>")
    if ($r.Tail) { [void]$b.Append("<tr><td colspan='6'><code>$(Enc $r.Tail)</code></td></tr>") }
}
[void]$b.Append("</table></div><div class='card'><b>Open PRs</b><table><tr><th>PR</th><th>CI</th><th>Tester</th><th>Reviewer</th><th>Updated</th></tr>")
foreach ($pr in $prs) {
    $ci = Ci $pr.statusCheckRollup
    [void]$b.Append("<tr><td><a href='$($pr.url)'>#$($pr.number)</a> $(Enc $pr.title)$(if ($pr.isDraft) { ' (draft)' })</td><td class='$(if ($ci -eq 'green') {'ok'} elseif ($ci -eq 'red') {'bad'})'>$ci</td><td>$(Verdict $pr.comments 'FUNCTIONAL-TEST')</td><td>$(Verdict $pr.comments 'REVIEW')</td><td>$(Ago $pr.updatedAt)</td></tr>")
}
[void]$b.Append("</table></div><div class='card'><b>Queue</b> (agent-ready, not started)<br>")
foreach ($i in $issues | Where-Object { $_.labels.name -contains "agent-ready" -and $_.labels.name -notcontains "in-progress" }) { [void]$b.Append("&bull; #$($i.number) $(Enc $i.title)<br>") }
[void]$b.Append("</div></body></html>")

$tmp = "$out.tmp"
Set-Content -Path $tmp -Value $b.ToString() -Encoding UTF8
Move-Item -Force $tmp $out
