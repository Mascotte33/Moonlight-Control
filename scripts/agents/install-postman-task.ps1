$script = Join-Path $PSScriptRoot "postman.ps1"
$launcher = Join-Path $PSScriptRoot "run-hidden.vbs"
$action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "`"$launcher`" `"$script`""
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskName "Moonlight Control Postman" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Unregister-ScheduledTask -TaskName "Moonlight Control Lead" -Confirm:$false -ErrorAction SilentlyContinue
Get-ScheduledTask -TaskName "Moonlight Control Postman" | Select-Object TaskName, State
