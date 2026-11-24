param([string]$StateDir = (Join-Path $env:LOCALAPPDATA "moonlight-control"))
$inbox = Join-Path $StateDir "inbox"
$done = Join-Path $inbox "done"
New-Item -ItemType Directory -Force $done | Out-Null
$messages = @(Get-ChildItem $inbox -Filter *.msg | Sort-Object Name | ForEach-Object {
    Get-Content $_.FullName
    Move-Item $_.FullName $done -Force
})
$text = ($messages -join "; ") -replace "'", ""
$prompt = "You are the lead agent (.claude/agents/lead.md). The Lead chat is not listening, so you run headless for one pass. Inbox: $text. Handle these messages and continue the plan, then stop."
$cmd = "cd ~/moonlight-control && git fetch -q origin main && (git worktree add --detach ~/mlc-lead origin/main 2>/dev/null || git -C ~/mlc-lead checkout -q --detach origin/main) && cd ~/mlc-lead && echo START `$(date +%s) >> ~/mlc-lead.log && claude -p '$prompt' --agent lead --model claude-sonnet-5-5 --effort medium --max-turns 60 --output-format stream-json --verbose --permission-mode acceptEdits --allowedTools 'Bash(git *)' 'Bash(gh *)' 'Bash(pwsh *)' Read Glob Grep Edit Write < /dev/null >> ~/mlc-lead.log 2>&1"
Start-Process wsl.exe -ArgumentList '-e', 'bash', '-lc', "`"$cmd`"" -WindowStyle Hidden
