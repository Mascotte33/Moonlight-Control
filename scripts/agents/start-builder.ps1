param([Parameter(Mandatory)][int]$Issue)
$prompt = "You are the builder agent (.claude/agents/builder.md). Implement issue #$Issue, open its PR, update verify/features/ and prove it with verify/scripts/mlc-verify, mark the PR ready, wait for CI with gh pr checks --watch, fix failures, then stop."
$tools = "'Bash(git *)' 'Bash(gh *)' 'Bash(uv *)' 'Bash(verify/scripts/mlc-verify *)' 'Bash(docker *)' Read Glob Grep Edit Write"
$cmd = "cd ~/moonlight-control && git fetch -q origin main && (git worktree add -B claude/issue-$Issue ~/mlc-builder-$Issue origin/main 2>/dev/null || true) && cd ~/mlc-builder-$Issue && echo START `$(date +%s) >> ~/mlc-builder-$Issue.log && claude -p '$prompt' --agent builder --model claude-opus-5-5 --effort high --max-turns 150 --output-format stream-json --verbose --permission-mode acceptEdits --allowedTools $tools < /dev/null >> ~/mlc-builder-$Issue.log 2>&1"
Start-Process wsl.exe -ArgumentList '-e', 'bash', '-lc', "`"$cmd`"" -WindowStyle Hidden
