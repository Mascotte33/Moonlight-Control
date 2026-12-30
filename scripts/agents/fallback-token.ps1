param([Parameter(Mandatory)]$State, [Parameter(Mandatory)]$Gate, [int]$TimeoutSec = 30)
if ($null -eq $Gate.token) {
    $call = & (Join-Path $PSScriptRoot "invoke-wsl.ps1") ((Get-Content (Join-Path $PSScriptRoot "fallback-token.sh") -Raw).Trim()) $TimeoutSec
    $line = @($call.lines | Where-Object { $_ -match '^token \d+$' })[0]
    $Gate.token = if ($line) { [long]($line -replace '\D') } else { 0 }
    if ($Gate.token -and -not $State.logins) { $State.logins = [pscustomobject]@{ main = 0; fallback = 0; refused = 0; told = $false; unknown = 0; quiet = $false } }
}
if ($Gate.token -and $Gate.token -ne $State.logins.refused) { $Gate.token }
