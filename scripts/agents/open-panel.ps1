$state = Join-Path $env:LOCALAPPDATA "moonlight-control"
New-Item -ItemType Directory -Force $state | Out-Null
Copy-Item -Force (Join-Path $PSScriptRoot "panel.html") (Join-Path $state "panel.html")
$up = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
if (-not $up) {
    Start-Process wscript.exe -ArgumentList "`"$(Join-Path $PSScriptRoot "run-hidden.vbs")`"", "`"$(Join-Path $PSScriptRoot "serve-panel.ps1")`""
    Start-Sleep -Seconds 2
}
Start-Process "http://127.0.0.1:8765/panel.html"
& (Join-Path $PSScriptRoot "write-panel.ps1")
