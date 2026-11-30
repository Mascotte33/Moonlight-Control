param([string[]]$Running = @(), [scriptblock]$Send, [int]$Slots = 2)
$project = "PVT_kwHOBhKdj84BtT28"
$field = "PVTSSF_lAHOBhKdj84BtT28zhrd7j4"
$backlog = "950dcb0a"
$inProgress = "e686d272"

$free = $Slots - @($Running | Where-Object { $_ } | Select-Object -Unique).Count
if ($free -le 0) { return }
$board = gh project item-list 1 --owner Mascotte33 --limit 200 --format json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $board) { return }
$ready = @($board.items | Where-Object {
        $_.status -eq "Ready" -and @($_.labels) -notcontains "blocked" -and @($_.labels) -notcontains "needs-human" -and $_.content.type -eq "Issue" -and $_.content.repository -eq "Mascotte33/Moonlight-Control"
    })
foreach ($item in $ready) {
    if ($free -le 0) { break }
    $n = $item.content.number
    if ("$n" -in $Running) { continue }
    $body = "$($item.content.body)"
    $missing = @(
        if ($body -notmatch "(?m)^## Acceptance criteria") { "acceptance criteria" }
        if ($body -notmatch "(?i)\btests?\b") { "a test" }
        if ($body -notmatch "(?m)^## Files") { "a file scope" }
    )
    if ($missing) {
        gh project item-edit --project-id $project --id $item.id --field-id $field --single-select-option-id $backlog | Out-Null
        if ($LASTEXITCODE -ne 0) { continue }
        & $Send "dispatcher" "issue #$n" "SKIPPED" ("not ready, missing " + ($missing -join ", ") + "; moved back to Backlog") $item.content.url
        continue
    }
    gh project item-edit --project-id $project --id $item.id --field-id $field --single-select-option-id $inProgress | Out-Null
    if ($LASTEXITCODE -ne 0) { continue }
    gh issue edit $n --repo Mascotte33/Moonlight-Control --add-label in-progress | Out-Null
    $note = if ($LASTEXITCODE -ne 0) { "builder started from the board; in-progress label failed" } else { "builder started from the board" }
    & (Join-Path $PSScriptRoot "start-builder.ps1") -Issue $n
    & $Send "dispatcher" "issue #$n" "READY" $note $item.content.url
    $free--
}
