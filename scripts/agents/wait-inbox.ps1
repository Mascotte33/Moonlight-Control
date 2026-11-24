param([string]$StateDir = (Join-Path $env:LOCALAPPDATA "moonlight-control"), [int]$PollSeconds = 30)
$inbox = Join-Path $StateDir "inbox"
$done = Join-Path $inbox "done"
New-Item -ItemType Directory -Force $done | Out-Null
$dbFile = Join-Path $StateDir "postman.json"
function Test-Paused { (Test-Path $dbFile) -and ((Get-Content $dbFile -Raw | ConvertFrom-Json).pausedUntil -gt [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) }
while (-not (Get-ChildItem $inbox -Filter *.msg) -or (Test-Paused)) { Start-Sleep $PollSeconds }
Get-ChildItem $inbox -Filter *.msg | Sort-Object Name | ForEach-Object {
    Get-Content $_.FullName
    Move-Item $_.FullName $done -Force
}
