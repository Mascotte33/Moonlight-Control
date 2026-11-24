param([ValidateSet("check", "save")][string]$Mode = "check", [switch]$Chat)
$state = Join-Path $env:LOCALAPPDATA "moonlight-control"
New-Item -ItemType Directory -Force $state | Out-Null
$seenFile = Join-Path $state "lead-seen.txt"
if ($Chat) { Set-Content (Join-Path $state "lead-chat-alive.txt") (Get-Date).ToString("o") }

$issues = gh issue list --state open --limit 100 --json number,updatedAt,labels | Out-String
$prs = gh pr list --state open --limit 100 --json number,updatedAt,headRefOid,isDraft | Out-String
$builders = wsl.exe -e bash -lc "pgrep -af 'claude -p.*--agent builder' | grep -o 'issue #[0-9]*' | sort" | Out-String
$sha = [Security.Cryptography.SHA256]::Create()
$print = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($issues + $prs + $builders)))

if ($Mode -eq "save") { Set-Content $seenFile $print; "SAVED"; exit 0 }
$fresh = (Test-Path $seenFile) -and (((Get-Date) - (Get-Item $seenFile).LastWriteTime).TotalHours -lt 24)
if ($fresh -and ((Get-Content $seenFile -Raw).Trim() -eq $print)) { "UNCHANGED" } else { "CHANGED" }
