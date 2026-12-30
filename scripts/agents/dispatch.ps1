param([string[]]$Running = @(), [scriptblock]$Send, [scriptblock]$GetLogin = { "main" }, [int]$Slots = 2)
$project = "PVT_kwHOBhKdj84BtT28"
$field = "PVTSSF_lAHOBhKdj84BtT28zhrd7j4"
$backlog = "950dcb0a"
$inProgress = "e686d272"
$here = "Mascotte33/Moonlight-Control"
$other = "Mascotte33/Moonlight"
$query = 'query($id: ID!, $status: String!, $filter: String!) { node(id: $id) { ... on ProjectV2 { items(first: 50, query: $filter) { nodes { id status: fieldValueByName(name: $status) { ... on ProjectV2ItemFieldSingleSelectValue { name } } content { type: __typename ... on Issue { number url body repository { nameWithOwner } labels(first: 20) { nodes { name } } } } } } } } }'

$free = $Slots - @($Running | Where-Object { $_ } | Select-Object -Unique).Count
if ($free -le 0) { return }
$board = gh api graphql -f query=$query -f id=$project -f status=Status -f filter="status:Ready" | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $board) { return }
$ready = @($board.data.node.items.nodes | Where-Object {
        $labels = @($_.content.labels.nodes.name)
        $_.status.name -eq "Ready" -and $labels -notcontains "blocked" -and $labels -notcontains "needs-human" -and $_.content.type -eq "Issue" -and $_.content.repository.nameWithOwner -in $here, $other
    })
foreach ($item in $ready) {
    if ($free -le 0) { break }
    $n = $item.content.number
    $repo = $item.content.repository.nameWithOwner
    $id, $ref = if ($repo -eq $other) { "ml$n", "issue Moonlight#$n" } else { "$n", "issue #$n" }
    if ($id -in $Running) { continue }
    $body = "$($item.content.body)"
    $missing = @(
        if ($body -notmatch "(?m)^## Acceptance criteria") { "acceptance criteria" }
        if ($body -notmatch "(?i)\btests?\b") { "a test" }
        if ($body -notmatch "(?m)^## Files") { "a file scope" }
    )
    $blocker = if ($missing) { "not ready, missing " + ($missing -join ", ") }
    elseif (& (Join-Path $PSScriptRoot "claude-scope.ps1") -Body $body) { "not ready, ## Files lists a path under .claude/, which builders may not write" }
    elseif ($oversize = & (Join-Path $PSScriptRoot "oversize-scope.ps1") -Body $body) { "too big, $oversize" }
    elseif ($repo -eq $other) {
        $names = @(gh api --paginate "repos/$other/labels?per_page=100" --jq ".[].name")
        if ($LASTEXITCODE -ne 0) { continue }
        if ($names -notcontains "safety-critical") { "$other has no safety-critical label, so the model rule cannot apply" }
    }
    if ($blocker) {
        gh project item-edit --project-id $project --id $item.id --field-id $field --single-select-option-id $backlog | Out-Null
        if ($LASTEXITCODE -ne 0) { continue }
        & $Send "dispatcher" $ref "SKIPPED" "$blocker; moved back to Backlog" $item.content.url
        continue
    }
    $account = & $GetLogin
    if (-not $account) { return }
    gh project item-edit --project-id $project --id $item.id --field-id $field --single-select-option-id $inProgress | Out-Null
    if ($LASTEXITCODE -ne 0) { continue }
    $note = "builder started from the board"
    $target = @{ Issue = $n; Login = $account }
    if ($repo -eq $other) { $target.Repo = $repo }
    else {
        gh issue edit $n --repo $here --add-label in-progress | Out-Null
        if ($LASTEXITCODE -ne 0) { $note += "; in-progress label failed" }
    }
    & (Join-Path $PSScriptRoot "start-builder.ps1") @target
    & $Send "dispatcher" $ref "READY" $note $item.content.url
    $free--
}
