$week = Get-Date -UFormat "%Y-w%V"
$prompt = "You are the auditor agent (.claude/agents/auditor.md). Do this week's audit ($week) and open its one self-improvement PR, then stop."
$cmd = "cd ~/moonlight-control && git fetch -q origin main && (git worktree add -B claude/audit-$week ~/mlc-auditor origin/main 2>/dev/null || git -C ~/mlc-auditor checkout -B claude/audit-$week origin/main) && cd ~/mlc-auditor && echo START `$(date +%s) >> ~/mlc-auditor.log && claude -p '$prompt' --agent auditor --max-turns 80 --output-format stream-json --verbose --permission-mode acceptEdits --allowedTools 'Bash(git *)' 'Bash(gh *)' 'Bash(uv *)' Read Glob Grep Edit Write < /dev/null >> ~/mlc-auditor.log 2>&1"
Start-Process wsl.exe -ArgumentList '-e', 'bash', '-lc', "`"$cmd`"" -WindowStyle Hidden
