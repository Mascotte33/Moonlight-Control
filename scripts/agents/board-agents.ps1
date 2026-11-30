param($Board, $Builders, $Prs)

function Get-Verdict($value, $good, $bad) {
    if ($value -in $good) { "ok" } elseif ($value -in $bad) { "fail" } else { "waiting" }
}

foreach ($column in @($Board.columns)) {
    foreach ($item in @($column.items)) {
        $agents = @()
        $build = @($Builders | Where-Object { $_.running -and $_.issue -eq $item.number }) | Select-Object -First 1
        if ($build) { $agents += [pscustomobject]@{ role = "builder"; state = "working"; detail = [string]$build.activity } }
        $pr = @($Prs | Where-Object { $_.headRefName -eq "claude/issue-$($item.number)" }) | Select-Object -First 1
        if ($pr) {
            $agents += [pscustomobject]@{ role = "tester"; state = (Get-Verdict $pr.tester @("PASS", "SKIPPED") @("FAIL", "INVALID")); detail = [string]$pr.tester }
            $agents += [pscustomobject]@{ role = "reviewer"; state = (Get-Verdict $pr.reviewer @("APPROVE") @("CHANGES-REQUESTED", "INVALID")); detail = [string]$pr.reviewer }
        }
        $item | Add-Member -NotePropertyName agents -NotePropertyValue @($agents) -Force
    }
}
$Board
