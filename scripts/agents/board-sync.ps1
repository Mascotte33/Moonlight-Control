param($Db, $Prs = @(), $Running = @(), [scriptblock]$Send, [int]$PrListLimit = 20)
$repo = "Mascotte33/Moonlight-Control"
$project = "PVT_kwHOBhKdj84BtT28"
$maxReady = 3
$listLimit = 1000
$query = 'query($id: ID!, $status: String!, $endCursor: String) { node(id: $id) { ... on ProjectV2 { items(first: 100, after: $endCursor) { pageInfo { hasNextPage endCursor } nodes { id status: fieldValueByName(name: $status) { ... on ProjectV2ItemFieldSingleSelectValue { name } } content { type: __typename ... on Issue { number repository { nameWithOwner } } } } } } } }'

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
    $body -match "(?m)^## Acceptance criteria" -and $body -match "(?i)\btests?\b" -and $body -match "(?m)^## Files" -and
    -not (& (Join-Path $PSScriptRoot "claude-scope.ps1") -Body $body) -and
    -not (& (Join-Path $PSScriptRoot "oversize-scope.ps1") -Body $body)
}

function Stop-BoardSync($reason) {
    $Db.boardSig = ""
    if (-not $Db.boardDown) {
        $Db.boardDown = $true
        & $Send "postman" "board" "FAILED" "$reason; board left unchanged until gh answers" ""
    }
    exit 0
}

$issuesRaw = gh api --paginate --slurp "repos/{owner}/{repo}/issues?state=all&per_page=100"
if ($LASTEXITCODE -ne 0) { Stop-BoardSync "gh api issues failed" }
$issues = @(& (Join-Path $PSScriptRoot "flatten-pages.ps1") -Json ($issuesRaw -join "`n") | Where-Object { -not $_.pull_request } | ForEach-Object {
        [pscustomobject]@{ number = $_.number; state = "$($_.state)".ToUpper(); createdAt = $_.created_at; labels = @($_.labels | ForEach-Object { [pscustomobject]@{ name = $_.name } }); body = $_.body; url = $_.html_url }
    })
$shape = [pscustomobject]@{
    issues = @($issues | ForEach-Object { [pscustomobject]@{ n = $_.number; s = $_.state; l = @($_.labels.name); b = "$($_.body)" } })
    prs = @($Prs | ForEach-Object { [pscustomobject]@{ n = $_.number; h = $_.headRefName; d = $_.isDraft } })
    running = @($Running | Sort-Object)
}
$sig = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $shape -Depth 6 -Compress)))).Replace("-", "")
if ($Db.boardSig -eq $sig -and -not $Db.boardDown) { return }
$pages = gh api graphql --paginate --slurp -f query=$query -f id=$project -f status=Status | Out-String | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $pages) { Stop-BoardSync "reading the board failed" }
$board = @($pages.data.node.items.nodes)
if ($board.Count -ge $listLimit -or $issues.Count -ge $listLimit) { Stop-BoardSync "board or issue list reached $listLimit items" }
$fields = gh project field-list 1 --owner Mascotte33 --format json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $fields) { Stop-BoardSync "gh project field-list failed" }
$status = @($fields.fields | Where-Object { $_.name -eq "Status" })[0]
if (-not $status) { Stop-BoardSync "board has no Status field" }
$options = @{}
foreach ($o in @($status.options)) { $options[$o.name] = $o.id }
$Db.boardDown = $false

$items = @{}
foreach ($it in @($board | Where-Object { $_.content.type -eq "Issue" -and $_.content.repository.nameWithOwner -eq $repo })) { $items["$($it.content.number)"] = $it }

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
        status = if ($it) { "$($it.status.name)" } else { "" }
        openPr = @($own | Where-Object { -not $_.isDraft }).Count -gt 0
        prsTruncated = @($Prs).Count -ge $PrListLimit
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
$Db.boardSig = $sig
