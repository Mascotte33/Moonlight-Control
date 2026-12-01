param([switch]$Force)
$name = "Moonlight Control Watchdog"
if ((Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) -and -not $Force) {
    Get-ScheduledTask -TaskName $name | Select-Object TaskName, State
    return
}
$script = Join-Path $PSScriptRoot "watchdog.ps1"
$launcher = Join-Path $PSScriptRoot "run-hidden.vbs"
$action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "`"$launcher`" `"$script`""
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Get-ScheduledTask -TaskName $name | Select-Object TaskName, State
