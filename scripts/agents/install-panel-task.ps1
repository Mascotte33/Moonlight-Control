$script = Join-Path $PSScriptRoot "write-panel.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 1)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName "Moonlight Control Panel" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "Agent team.lnk"))
$shortcut.TargetPath = Join-Path $env:LOCALAPPDATA "moonlight-control\panel.html"
$shortcut.Save()
Get-ScheduledTask -TaskName "Moonlight Control Panel" | Select-Object TaskName, State
