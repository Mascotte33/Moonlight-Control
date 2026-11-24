$ErrorActionPreference = "Stop"
$wslScript = "/mnt/" + $PSScriptRoot.Substring(0, 1).ToLower() + ($PSScriptRoot.Substring(2) -replace "\\", "/") + "/export-tokens.py"
$state = Join-Path $env:LOCALAPPDATA "moonlight-control"
New-Item -ItemType Directory -Force $state | Out-Null
$out = wsl.exe -e python3 $wslScript 2>&1 | Out-String
Add-Content (Join-Path $state "tokens-export.log") ("{0} {1}" -f (Get-Date -Format "o"), $out.Trim())
