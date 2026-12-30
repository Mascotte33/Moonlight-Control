param($Checks, [string]$Workflow = "")
$all = @(@($Checks) | Where-Object { $_ -and $_.context -notin "functional-test", "review" })
$present = @(foreach ($c in $all) {
        $replaced = $c.conclusion -in "CANCELLED", "FAILURE" -and $c.workflowName -and @($all | Where-Object {
                $_.workflowName -eq $c.workflowName -and $_.name -eq $c.name -and $_.conclusion -ne "SKIPPED" -and
                (-not $_.conclusion -or ($c.startedAt -and $_.startedAt -and [datetimeoffset]$_.startedAt -gt [datetimeoffset]$c.startedAt))
            }).Count
        if (-not $replaced) { $c }
    })
$values = @($present | ForEach-Object {
        $v = if ($_.rerunning) { "PENDING" } elseif ($_.conclusion) { $_.conclusion } else { $_.state }
        ([string]$v).ToUpper()
    })
if (-not $values.Count) { return "none" }
if (@($values | Where-Object { $_ -and $_ -notin "SUCCESS", "SKIPPED", "NEUTRAL", "PENDING", "EXPECTED" }).Count) { return "red" }
if ($Workflow -and -not @($present | Where-Object { $_.workflowName -eq $Workflow -and ([string]$_.conclusion).ToUpper() -ne "SKIPPED" }).Count) { return "none" }
if (@($values | Where-Object { $_ -notin "SUCCESS", "SKIPPED", "NEUTRAL" }).Count) { return "running" }
"green"
