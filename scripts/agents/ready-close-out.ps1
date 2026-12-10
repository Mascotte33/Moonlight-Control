param($Db, [object[]]$Prs = @(), [scriptblock]$Send)
foreach ($p in $Prs) {
    if (-not $p.isDraft -or $p.labels.name -notcontains "phase-close" -or $p.labels.name -contains "needs-human") { continue }
    if ($p.headRefName -notmatch '^claude/issue-\d+$') { continue }
    gh pr ready $p.number | Out-Null
    if ($LASTEXITCODE -eq 0) { continue }
    if (@($Db.readyFailed) -contains $p.number) { continue }
    $Db | Add-Member readyFailed @(@($Db.readyFailed | Where-Object { $_ }) + $p.number) -Force
    & $Send "postman" "PR #$($p.number)" "STALLED" "close-out PR could not be marked ready, so CI has not started" $p.url
}
