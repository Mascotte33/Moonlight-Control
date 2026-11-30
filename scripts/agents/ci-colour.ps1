param($Checks, [string]$Workflow = "")
$present = @(@($Checks) | Where-Object { $_ })
$values = @($present | ForEach-Object {
        $v = if ($_.conclusion) { $_.conclusion } else { $_.state }
        ([string]$v).ToUpper()
    })
if (-not $values.Count) { return "none" }
if (@($values | Where-Object { $_ -and $_ -notin "SUCCESS", "SKIPPED", "NEUTRAL", "PENDING", "EXPECTED" }).Count) { return "red" }
if ($Workflow -and -not @($present | Where-Object { $_.workflowName -eq $Workflow -and ([string]$_.conclusion).ToUpper() -ne "SKIPPED" }).Count) { return "none" }
if (@($values | Where-Object { $_ -notin "SUCCESS", "SKIPPED", "NEUTRAL" }).Count) { return "running" }
"green"
