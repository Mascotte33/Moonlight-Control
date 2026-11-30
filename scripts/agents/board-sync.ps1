param($Db, $Prs = @(), $Running = @(), [scriptblock]$Send)
$repo = "Mascotte33/Moonlight-Control"
$project = "PVT_kwHOBhKdj84BtT28"
$maxReady = 3
$listLimit = 1000
$prListLimit = 20

$rules = @(
    @{ name = "closed-done"; to = "Done"; when = { param($i) $i.closed } },
    @{ name = "blocked-backlog"; to = "Backlog"; when = { param($i) $i.status -ne "Done" -and $i.blockedOrSplit -and -not $i.openPr -and -not $i.running } },
    @{ name = "held-not-ready"; to = "Backlog"; when = { param($i) $i.held -and $i.status -eq "Ready" } },
    @{ name = "no-status-backlog"; to = "Backlog"; when = { param($i) -not $i.status } },
    @{ name = "pr-review"; to = "Review"; when = { param($i) $i.status -eq "In progress" -and $i.openPr } },
    @{ name = "pr-gone-or-draft"; to = "In progress"; when = { param($i) $i.status -eq "Review" -and -not $i.openPr -and -not $i.held -and -not $i.prsTruncated } }
)

function Get-Target($i) {
    foreach ($r in $rules) { if (& $r.when $i) { return $r.to } }
    return $i.status
}

function Test-Promotable($i, $body) {
    $i.labels -contains "agent-ready" -and -not $i.held -and $i.labels -notcontains "machine" -and
    $body -match "(?m)^## Acceptance criteria" -and $body -match "(?i)\btests?\b" -and $body -match "(?m)^## Files"
}

function Stop-BoardSync($reason) {
    if (-not $Db.boardDown) {
        $Db.boardDown = $true
        & $Send "postman" "board" "FAILED" "$reason; board left unchanged until gh answers" ""
    }
    exit 0
}

$issues = @(gh issue list --repo $repo --state all --limit $listLimit --json "number,state,createdAt,labels,body,url" | ConvertFrom-Json | ForEach-Object { $_ })
if ($LASTEXITCODE -ne 0) { Stop-BoardSync "gh issue list failed" }
$board = gh project item-list 1 --owner Mascotte33 --limit $listLimit --format json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $board) { Stop-BoardSync "gh project item-list failed" }
if (@($board.items).Count -ge $listLimit -or $issues.Count -ge $listLimit) { Stop-BoardSync "board or issue list reached $listLimit items" }
$fields = gh project field-list 1 --owner Mascotte33 --format json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $fields) { Stop-BoardSync "gh project field-list failed" }
$status = @($fields.fields | Where-Object { $_.name -eq "Status" })[0]
if (-not $status) { Stop-BoardSync "board has no Status field" }
$options = @{}
foreach ($o in @($status.options)) { $options[$o.name] = $o.id }
$Db.boardDown = $false

$items = @{}
foreach ($it in @($board.items | Where-Object { $_.content.type -eq "Issue" -and $_.content.repository -eq $repo })) { $items["$($it.content.number)"] = $it }

$states = @()
foreach ($issue in $issues) {
    $n = "$($issue.number)"
    $labels = @($issue.labels | ForEach-Object { $_.name })
    $it = $items[$n]
    $open = $issue.state -eq "OPEN"
    if (-not $it -and -not $open) { continue }
    $own = @($Prs | Where-Object { $_.headRefName -match "^claude/issue-$n(\D|$)" })
    $states += [pscustomobject]@{
        number = $n; issue = $issue; item = $it; labels = $labels; closed = -not $open
        status = if ($it) { "$($it.status)" } else { "" }
        openPr = @($own | Where-Object { -not $_.isDraft }).Count -gt 0
        prsTruncated = @($Prs).Count -ge $prListLimit
        running = @($Running) -contains $n
        held = $labels -contains "blocked" -or $labels -contains "needs-human"
        blockedOrSplit = $labels -contains "blocked" -or $labels -contains "split"
    }
}

function Set-Status($s, $to) {
    if (-not $options.Contains($to)) { Stop-BoardSync "board has no $to status" }
    gh project item-edit --project-id $project --id $s.item.id --field-id $status.id --single-select-option-id $options[$to] | Out-Null
    if ($LASTEXITCODE -ne 0) { Stop-BoardSync "gh project item-edit failed" }
    $s.status = $to
}

foreach ($s in $states) {
    if (-not $s.item) {
        $added = gh project item-add 1 --owner Mascotte33 --url $s.issue.url --format json | ConvertFrom-Json
        if ($LASTEXITCODE -ne 0 -or -not $added.id) { Stop-BoardSync "gh project item-add failed" }
        $s.item = [pscustomobject]@{ id = $added.id }
    }
    $to = Get-Target $s
    if ($to -ne $s.status) { Set-Status $s $to }
}

$ready = @($states | Where-Object { $_.status -eq "Ready" -and -not $_.closed }).Count
$candidates = @($states | Where-Object { $_.status -eq "Backlog" -and -not $_.closed -and (Test-Promotable $_ "$($_.issue.body)") } | Sort-Object { [DateTime]$_.issue.createdAt })
foreach ($s in $candidates) {
    if ($ready -ge $maxReady) { break }
    Set-Status $s "Ready"
    $ready++
}
