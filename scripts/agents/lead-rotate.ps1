param($State, [scriptblock]$Send, [int]$TimeoutSec = 30, [long]$Limit = 8000000)
$root = $PSScriptRoot -replace '\\', '/'
if ($root -match '^([A-Za-z]):(.*)$') { $root = "/mnt/" + $Matches[1].ToLower() + $Matches[2] }
$call = & (Join-Path $PSScriptRoot "invoke-wsl.ps1") "python3 '$root/lead-session-tokens.py'" $TimeoutSec
if (-not $call.ok) { return }
$line = @($call.lines | Where-Object { $_ -match '^\{.*\}$' })[-1]
if (-not $line) { return }
$session = $line | ConvertFrom-Json
if ($session.tokens -le $Limit -or @($State.rotated) -contains $session.session_id) { return }
$total = [string]::Format([Globalization.CultureInfo]::InvariantCulture, "{0:0.0}M", $session.tokens / 1e6)
$name = if ($session.title) { $session.title -replace '[|\r\n]', '/' } else { $session.session_id }
& $Send "postman" "lead" "ROTATE" "session $name is at $total tokens; if that is this chat, write a hand-over note, start the successor chat (lead:phase<N>_successor<M+1>) and stop" ""
$State.rotated = @(@($State.rotated) + $session.session_id | Where-Object { $_ } | Select-Object -Last 20)
