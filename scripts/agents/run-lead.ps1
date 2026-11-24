$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$state = Join-Path $env:LOCALAPPDATA "moonlight-control"
New-Item -ItemType Directory -Force $state | Out-Null
$lock = Join-Path $state "lead.lock"
$nextFile = Join-Path $state "lead-next-run.txt"
$log = Join-Path $state ("lead-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".log")
$seenFile = Join-Path $state "lead-seen.txt"
$heartbeatHours = 24
$now = Get-Date

try { & (Join-Path $PSScriptRoot "ensure-agent-tasks.ps1") } catch { Add-Content (Join-Path $state "ensure.log") "$now $_" }

function Get-TeamFingerprint {
    $issues = gh issue list --state open --limit 100 --json number,updatedAt,labels | Out-String
    $prs = gh pr list --state open --limit 100 --json number,updatedAt,headRefOid,isDraft | Out-String
    $builders = wsl.exe -e bash -lc "pgrep -af 'claude -p.*--agent builder' | grep -o 'issue #[0-9]*' | sort" | Out-String
    $sha = [Security.Cryptography.SHA256]::Create()
    [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($issues + $prs + $builders)))
}

if (Test-Path $nextFile) {
    $next = [datetime]::Parse((Get-Content $nextFile -Raw).Trim())
    if ($now -lt $next) { exit 0 }
}
if ((Test-Path $lock) -and (($now - (Get-Item $lock).LastWriteTime).TotalHours -lt 3)) { exit 0 }
Set-Location $repo
if (Test-Path $seenFile) {
    $seen = Get-Item $seenFile
    $quiet = ($now - $seen.LastWriteTime).TotalHours -lt $heartbeatHours
    if ($quiet -and ((Get-Content $seenFile -Raw).Trim() -eq (Get-TeamFingerprint))) { exit 0 }
}
New-Item -ItemType File -Force $lock | Out-Null

try {
    git pull --ff-only --quiet
    $prompt = "You are the lead agent. Follow .claude/agents/lead.md for one run, then stop."
    $tools = @("Read", "Glob", "Grep", "Edit", "Write", "Bash(git *)", "Bash(gh *)", "Bash(powershell *)", "Bash(wsl *)", "ToolSearch", "ArtifactData")
    $out = & claude -p $prompt --agent lead --model claude-sonnet-5-5 --effort medium --max-turns 60 --output-format json --permission-mode acceptEdits --allowedTools @tools 2>&1 | Tee-Object -FilePath $log
    $text = ($out | Out-String)
    $result = $null
    try { $result = ($out | Where-Object { $_ -match '^\s*\{.*"type":"result"' } | Select-Object -Last 1) | ConvertFrom-Json } catch { }
    $failed = (-not $result) -or $result.is_error
    if ($failed -and $text -match "usage limit|session limit|limit reached|hit your limit|rate limit") {
        $reset = $null
        if ($text -match "\|(\d{10})") {
            $reset = [DateTimeOffset]::FromUnixTimeSeconds([int64]$Matches[1]).LocalDateTime.AddMinutes(2)
        }
        if (-not $reset) { $reset = $now.AddMinutes(30) }
        Set-Content $nextFile $reset.ToString("o")
        Add-Content $log "usage limit: next attempt $($reset.ToString('o'))"
    }
    else {
        Remove-Item $nextFile -Force -ErrorAction SilentlyContinue
        Set-Content $seenFile (Get-TeamFingerprint)
    }
}
finally {
    Remove-Item $lock -Force -ErrorAction SilentlyContinue
}
