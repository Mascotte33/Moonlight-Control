function Get-WatchdogDecision {
    param($Task, $State, [datetime]$Now, [int]$StaleMinutes = 11)
    $running = $Task -and $Task.State -eq "Running"
    $failures = 0
    $reason = $null
    if (-not $Task -or -not $Task.Exists) { $reason = "task is missing" }
    elseif (-not $Task.Enabled) { $reason = "task is disabled" }
    elseif (($Now - $Task.LastRunTime).TotalMinutes -gt $StaleMinutes) { $reason = "last run $($Task.LastRunTime.ToString('s')) is older than $StaleMinutes minutes" }
    elseif ($running -or $Task.LastTaskResult -eq 267011) { $failures = [int]$State.failures }
    else {
        if ($Task.LastTaskResult -ne 0) { $failures = [int]$State.failures + 1 }
        if ($failures -ge 2) { $reason = "last two runs failed (result 0x{0:X})" -f [uint32]$Task.LastTaskResult }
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

function Read-WatchdogState($Path) {
    $state = try { Get-Content $Path -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop } catch { $null }
    if (-not $state) { $state = [pscustomobject]@{ alerted = $false; failures = 0 } }
    $state
}
