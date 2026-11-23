$state = Join-Path $env:LOCALAPPDATA "moonlight-control"
New-Item -ItemType Directory -Force $state | Out-Null
$page = Join-Path $state "panel.html"
Copy-Item -Force (Join-Path $PSScriptRoot "panel.html") $page
Start-Process $page
& (Join-Path $PSScriptRoot "write-panel.ps1")
