param([string]$StateDir = (Join-Path $env:LOCALAPPDATA "moonlight-control"), [int]$PollSeconds = 30, [int]$HeartbeatMinutes = 30)
$inbox = Join-Path $StateDir "inbox"
$done = Join-Path $inbox "done"
New-Item -ItemType Directory -Force $done | Out-Null
$dbFile = Join-Path $StateDir "postman.json"
function Test-Paused { (Test-Path $dbFile) -and ((Get-Content $dbFile -Raw | ConvertFrom-Json).pausedUntil -gt [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) }
$beat = (Get-Date).AddMinutes($HeartbeatMinutes)
while (-not (Get-ChildItem $inbox -Filter *.msg) -or (Test-Paused)) {
    if ((Get-Date) -ge $beat -and -not (Test-Paused)) { "postman | lead | HEARTBEAT | no messages for $HeartbeatMinutes min, check the board |"; exit 0 }
    Start-Sleep $PollSeconds
}
Get-ChildItem $inbox -Filter *.msg | Sort-Object Name | ForEach-Object {
    Get-Content $_.FullName
    Move-Item $_.FullName $done -Force
}
