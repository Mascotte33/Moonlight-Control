param([string[]]$Lines, [Parameter(Mandatory)][long]$Now, [double]$Cap = 0.8)
if ($Lines -contains "refused") { return [pscustomobject]@{ state = "refused"; until = 0 } }
$unknown = [pscustomobject]@{ state = "unknown"; until = 0 }
try { $info = & (Join-Path $PSScriptRoot "usage.ps1") -Lines $Lines } catch { return $unknown }
if (-not $info) { return $unknown }
$until = 0
if ($info.status -eq "rejected") { $until = if ($info.resetsAt -gt $Now) { [long]$info.resetsAt } else { $Now + 3600 } }
foreach ($name in "five_hour", "seven_day") {
    $window = $info.unifiedWindows.$name
    $used = $window.utilization
    $resets = $window.resetsAt
    if ($null -eq $used -or $used -is [string] -or $used -is [bool] -or $resets -isnot [ValueType] -or $resets -is [bool]) {
        if ($until) { continue }
        return $unknown
    }
    if ([double]$used -ge $Cap -and $resets -gt $Now) { $until = [Math]::Max($until, [long]$resets) }
}
[pscustomobject]@{ state = $(if ($until) { "limited" } else { "free" }); until = $until }
