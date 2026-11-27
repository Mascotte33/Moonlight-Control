$ErrorActionPreference = "Stop"
$wslScript = "/mnt/" + $PSScriptRoot.Substring(0, 1).ToLower() + ($PSScriptRoot.Substring(2) -replace "\\", "/") + "/export-tokens.py"
$state = Join-Path $env:LOCALAPPDATA "moonlight-control"
New-Item -ItemType Directory -Force $state | Out-Null
$ErrorActionPreference = "Continue"
$out = wsl.exe -d Ubuntu-24.04 -e python3 $wslScript 2>&1 | Out-String
$code = $LASTEXITCODE
Add-Content (Join-Path $state "tokens-export.log") ("{0} exit={1} {2}" -f (Get-Date -Format "o"), $code, $out.Trim())
exit $code
