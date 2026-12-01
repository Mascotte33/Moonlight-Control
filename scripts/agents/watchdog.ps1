param([string]$TaskName = "Moonlight Control Postman", [string]$StateDir = (Join-Path $env:LOCALAPPDATA "moonlight-control"))
. (Join-Path $PSScriptRoot "watchdog-decision.ps1")
$stateFile = Join-Path $StateDir "watchdog.json"
$state = Read-WatchdogState $stateFile
$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
$info = if ($task) {
    $i = Get-ScheduledTaskInfo -TaskName $TaskName
    [pscustomobject]@{ Exists = $true; Enabled = $task.State -ne "Disabled"; State = [string]$task.State; LastRunTime = $i.LastRunTime; LastTaskResult = $i.LastTaskResult }
}
else { [pscustomobject]@{ Exists = $false } }
$decision = Get-WatchdogDecision -Task $info -State $state -Now (Get-Date)
if ($decision.state) {
    New-Item -ItemType Directory -Force $StateDir | Out-Null
    $decision.state | ConvertTo-Json | Set-Content $stateFile
}
else { Remove-Item $stateFile -ErrorAction SilentlyContinue }
$notify = Join-Path $PSScriptRoot "notify-user.ps1"
if ($decision.action -eq "alert") { & $notify -Title "Postman stopped" -Text "$TaskName`: $($decision.reason)" -Url "" }
if ($decision.action -eq "recover") { & $notify -Title "Postman recovered" -Text $decision.reason -Url "" }
