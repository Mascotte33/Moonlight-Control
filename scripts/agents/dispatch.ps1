param([string[]]$Running = @(), [scriptblock]$Send, [int]$Slots = 2)
$project = "PVT_kwHOBhKdj84BtT28"
$field = "PVTSSF_lAHOBhKdj84BtT28zhrd7j4"
$backlog = "950dcb0a"
$inProgress = "e686d272"

$free = $Slots - @($Running | Where-Object { $_ } | Select-Object -Unique).Count
if ($free -le 0) { return }
$board = gh project item-list 1 --owner Mascotte33 --limit 200 --format json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $board) { return }
foreach ($item in @($board.items | Where-Object { $_.status -eq "Ready" -and $_.content.type -eq "Issue" })) {
    if ($free -le 0) { break }
    $n = $item.content.number
    $body = "$($item.content.body)"
    $missing = @(
        if ($body -notmatch "(?m)^## Acceptance criteria") { "acceptance criteria" }
        if ($body -notmatch "(?i)test") { "a test" }
        if ($body -notmatch "(?m)^## Files") { "a file scope" }
    )
    if ($missing) {
        gh project item-edit --project-id $project --id $item.id --field-id $field --single-select-option-id $backlog | Out-Null
        & $Send "dispatcher" "issue #$n" "SKIPPED" ("not ready, missing " + ($missing -join ", ") + "; moved back to Backlog") $item.content.url
        continue
    }
    & (Join-Path $PSScriptRoot "start-builder.ps1") -Issue $n
    gh project item-edit --project-id $project --id $item.id --field-id $field --single-select-option-id $inProgress | Out-Null
    & $Send "dispatcher" "issue #$n" "READY" "builder started from the board" $item.content.url
    $free--
}
