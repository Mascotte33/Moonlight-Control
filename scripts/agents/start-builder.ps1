param([Parameter(Mandatory)][int]$Issue)
$prompt = "You are the builder agent (.claude/agents/builder.md). Implement issue #$Issue (if its PR exists and has merge conflicts, rebase it on origin/main first), open its PR, update verify/features/ and prove it with verify/scripts/mlc-verify, mark the PR ready and stop. Do not wait for CI or reviews: the Lead restarts you if CI is red or a verdict asks for changes; then fix only that."
$tools = "'Bash(git *)' 'Bash(gh *)' 'Bash(uv *)' 'Bash(verify/scripts/mlc-verify *)' 'Bash(docker *)' 'Bash(scripts/ci/*)' 'Bash(bash scripts/ci/*)' Read Glob Grep Edit Write"
$labels = (gh issue view $Issue --json labels | ConvertFrom-Json).labels.name
$model = if ($labels -contains "safety-critical") { "claude-opus-5-5" } else { "claude-sonnet-5-5" }
$cmd ="cd ~/moonlight-control && git fetch -q origin main && (git worktree add -B claude/issue-$Issue ~/mlc-builder-$Issue origin/main 2>/dev/null || true) && cd ~/mlc-builder-$Issue && echo START `$(date +%s) >> ~/mlc-builder-$Issue.log && claude -p '$prompt' --agent builder --model $model --effort medium --max-turns 60 --output-format stream-json --verbose --permission-mode acceptEdits --allowedTools $tools < /dev/null >> ~/mlc-builder-$Issue.log 2>&1"
Start-Process wsl.exe -ArgumentList '-e', 'bash', '-lc', "`"$cmd`"" -WindowStyle Hidden
