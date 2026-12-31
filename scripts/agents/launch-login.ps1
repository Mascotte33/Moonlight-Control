param([Parameter(Mandatory)]$State, [Parameter(Mandatory)]$Gate, [Parameter(Mandatory)][long]$Now, [scriptblock]$Send, [int]$TimeoutSec = 30)
if ($Gate.mainUntil -le $Now) { return "main" }
if ($Gate.asked) { return $Gate.answer }
$Gate.asked = $true
$token = & (Join-Path $PSScriptRoot "fallback-token.ps1") -State $State -Gate $Gate -TimeoutSec $TimeoutSec
if (-not $token) { return }
$logins = $State.logins
$logins.main = $Gate.mainUntil
if ($logins.fallback -gt $Now) { return }
$call = & (Join-Path $PSScriptRoot "invoke-wsl.ps1") ((Get-Content (Join-Path $PSScriptRoot "probe-fallback.sh") -Raw).Trim()) $TimeoutSec
$limit = & (Join-Path $PSScriptRoot "fallback-limit.ps1") -Lines $call.lines -Now $Now
$logins | Add-Member unread ($limit.state -eq "unknown") -Force
switch ($limit.state) {
    "refused" {
        & (Join-Path $PSScriptRoot "refuse-token.ps1") -State $State -Token $token -Send $Send
    }
    "limited" { $logins.fallback = $limit.until; $logins.quiet = $false }
    "unknown" { $logins.fallback = $Now + 900; $logins.quiet = $logins.unknown -eq $Gate.mainUntil; $logins.unknown = $Gate.mainUntil }
    "free" {
        $Gate.answer = "fallback"
        if (-not $logins.told) {
            $logins.told = $true
            $until = [DateTimeOffset]::FromUnixTimeSeconds($Gate.mainUntil).LocalDateTime
            & $Send "postman" "usage" "FALLBACK" "main login limited, builders start on the fallback login until $until" ""
        }
    }
}
$Gate.answer
