param([string[]]$Running = @(), [scriptblock]$Send, [int]$Slots = 2)
$project = "PVT_kwHOBhKdj84BtT28"
$field = "PVTSSF_lAHOBhKdj84BtT28zhrd7j4"
$backlog = "950dcb0a"
$inProgress = "e686d272"
$here = "Mascotte33/Moonlight-Control"
$other = "Mascotte33/Moonlight"

$free = $Slots - @($Running | Where-Object { $_ } | Select-Object -Unique).Count
if ($free -le 0) { return }
$board = gh project item-list 1 --owner Mascotte33 --limit 200 --format json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $board) { return }
$ready = @($board.items | Where-Object {
        $_.status -eq "Ready" -and @($_.labels) -notcontains "blocked" -and @($_.labels) -notcontains "needs-human" -and $_.content.type -eq "Issue" -and $_.content.repository -in $here, $other
    })
foreach ($item in $ready) {
    if ($free -le 0) { break }
    $n = $item.content.number
    $repo = $item.content.repository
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
    gh project item-edit --project-id $project --id $item.id --field-id $field --single-select-option-id $inProgress | Out-Null
    if ($LASTEXITCODE -ne 0) { continue }
    $note = "builder started from the board"
    $target = @{ Issue = $n }
    if ($repo -eq $other) { $target.Repo = $repo }
    else {
        gh issue edit $n --repo $here --add-label in-progress | Out-Null
        if ($LASTEXITCODE -ne 0) { $note += "; in-progress label failed" }
    }
    & (Join-Path $PSScriptRoot "start-builder.ps1") @target
    & $Send "dispatcher" $ref "READY" $note $item.content.url
    $free--
}
