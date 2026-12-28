$state = Join-Path $env:LOCALAPPDATA "moonlight-control"
New-Item -ItemType Directory -Force $state | Out-Null
Copy-Item -Force (Join-Path $PSScriptRoot "panel.html") (Join-Path $state "panel.html")
& (Join-Path $PSScriptRoot "start-panel-server.ps1")
Start-Process "http://127.0.0.1:8765/panel.html"
& (Join-Path $PSScriptRoot "write-panel.ps1")
