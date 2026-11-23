$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$state = Join-Path $env:LOCALAPPDATA "moonlight-control"
New-Item -ItemType Directory -Force $state | Out-Null
$lock = Join-Path $state "lead.lock"
$nextFile = Join-Path $state "lead-next-run.txt"
$log = Join-Path $state ("lead-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".log")
$intervalHours = 4
$now = Get-Date

if (Test-Path $nextFile) {
    $next = [datetime]::Parse((Get-Content $nextFile -Raw).Trim())
    if ($now -lt $next) { exit 0 }
}
if ((Test-Path $lock) -and (($now - (Get-Item $lock).LastWriteTime).TotalHours -lt 3)) { exit 0 }
New-Item -ItemType File -Force $lock | Out-Null

try {
    Set-Location $repo
    git pull --ff-only --quiet
    $prompt = "You are the lead agent. Follow .claude/agents/lead.md for one run, then stop."
    $tools = @("Read", "Glob", "Grep", "Edit", "Write", "Bash(git *)", "Bash(gh *)", "Bash(powershell *)")
    $out = & claude -p $prompt --agent lead --model claude-sonnet-5-5 --effort medium --max-turns 60 --permission-mode acceptEdits --allowedTools @tools 2>&1 | Tee-Object -FilePath $log
    $text = ($out | Out-String)
    if ($text -match "usage limit|limit reached|hit your limit|rate limit") {
        $reset = $null
        if ($text -match "\|(\d{10})") {
            $reset = [DateTimeOffset]::FromUnixTimeSeconds([int64]$Matches[1]).LocalDateTime.AddMinutes(2)
        }
        if (-not $reset) { $reset = $now.AddMinutes(30) }
        Set-Content $nextFile $reset.ToString("o")
        Add-Content $log "usage limit: next attempt $($reset.ToString('o'))"
    }
    else {
        Set-Content $nextFile $now.AddHours($intervalHours).ToString("o")
    }
}
finally {
    Remove-Item $lock -Force -ErrorAction SilentlyContinue
}
