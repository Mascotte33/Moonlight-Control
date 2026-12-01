function Get-WatchdogDecision {
    param($Task, $State, [datetime]$Now, [int]$StaleMinutes = 5)
    $failures = 0
    $reason = $null
    if (-not $Task -or -not $Task.Exists) { $reason = "task is missing" }
    elseif (-not $Task.Enabled) { $reason = "task is disabled" }
    elseif (($Now - $Task.LastRunTime).TotalMinutes -gt $StaleMinutes) { $reason = "last run $($Task.LastRunTime.ToString('s')) is older than $StaleMinutes minutes" }
    else {
        if ($Task.LastTaskResult -ne 0) { $failures = [int]$State.failures + 1 }
        if ($failures -ge 2) { $reason = "last two runs failed (result $($Task.LastTaskResult))" }
    }
    $alerted = [bool]$State.alerted
    if ($reason) {
        $action = if ($alerted) { "none" } else { "alert" }
        return [pscustomobject]@{ action = $action; reason = $reason; state = [pscustomobject]@{ alerted = $true; failures = $failures } }
    }
    if ($alerted) {
        return [pscustomobject]@{ action = "recover"; reason = "postman is running again"; state = $null }
    }
    [pscustomobject]@{ action = "none"; reason = $null; state = if ($failures -gt 0) { [pscustomobject]@{ alerted = $false; failures = $failures } } else { $null } }
}
