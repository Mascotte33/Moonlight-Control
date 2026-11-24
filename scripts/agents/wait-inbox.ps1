param([string]$StateDir = (Join-Path $env:LOCALAPPDATA "moonlight-control"), [int]$PollSeconds = 30)
$inbox = Join-Path $StateDir "inbox"
$done = Join-Path $inbox "done"
New-Item -ItemType Directory -Force $done | Out-Null
while (-not (Get-ChildItem $inbox -Filter *.msg)) { Start-Sleep $PollSeconds }
Get-ChildItem $inbox -Filter *.msg | Sort-Object Name | ForEach-Object {
    Get-Content $_.FullName
    Move-Item $_.FullName $done -Force
}
