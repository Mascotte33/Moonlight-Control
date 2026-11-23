$script = Join-Path $PSScriptRoot "write-panel.ps1"
$launcher = Join-Path $PSScriptRoot "run-hidden.vbs"
$action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "`"$launcher`" `"$script`""
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 1)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName "Moonlight Control Panel" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "Agent team.lnk"))
$shortcut.TargetPath = Join-Path $env:LOCALAPPDATA "moonlight-control\panel.html"
$shortcut.Save()
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script
Get-ScheduledTask -TaskName "Moonlight Control Panel" | Select-Object TaskName, State
