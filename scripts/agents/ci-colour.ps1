param($Checks)
$values = @(@($Checks) | Where-Object { $_ } | ForEach-Object {
        $v = if ($_.conclusion) { $_.conclusion } else { $_.state }
        ([string]$v).ToUpper()
    })
if (-not $values.Count) { return "none" }
if (@($values | Where-Object { $_ -and $_ -notin "SUCCESS", "SKIPPED", "NEUTRAL", "PENDING", "EXPECTED" }).Count) { return "red" }
if (@($values | Where-Object { $_ -notin "SUCCESS", "SKIPPED", "NEUTRAL" }).Count) { return "running" }
"green"
