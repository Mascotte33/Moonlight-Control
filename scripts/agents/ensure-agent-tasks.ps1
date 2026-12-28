$launcher = Join-Path $PSScriptRoot "run-hidden.vbs"
$shortcutPath = Join-Path ([Environment]::GetFolderPath("Desktop")) "Agent team.lnk"

function Test-HiddenTask($name, $script) {
    $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if (-not $task) { return $false }
    $action = $task.Actions | Select-Object -First 1
    ($action.Execute -match '(^|\\)wscript\.exe$') -and ($action.Arguments -like "*$script*")
}

$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcutPath)
$panelReady = (Test-HiddenTask "Moonlight Control Panel" "write-panel.ps1") -and ($shortcut.TargetPath -like "*wscript.exe") -and ($shortcut.Arguments -like "*open-panel.ps1*")
if (-not $panelReady) { & (Join-Path $PSScriptRoot "install-panel-task.ps1") | Out-Null }
if (-not (Test-HiddenTask "Moonlight Control Postman" "postman.ps1")) { & (Join-Path $PSScriptRoot "install-postman-task.ps1") | Out-Null }
if (-not (Test-HiddenTask "Moonlight Control Token Export" "run-tokens.ps1")) { & (Join-Path $PSScriptRoot "install-tokens-task.ps1") | Out-Null }
if (-not (Test-HiddenTask "Moonlight Control WSL" "keep-wsl.ps1")) { & (Join-Path $PSScriptRoot "install-wsl-task.ps1") | Out-Null }
if (-not (Test-HiddenTask "Moonlight Control Watchdog" "watchdog.ps1")) { & (Join-Path $PSScriptRoot "install-watchdog-task.ps1") | Out-Null }
