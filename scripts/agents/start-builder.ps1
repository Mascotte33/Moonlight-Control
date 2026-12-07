param([Parameter(Mandatory)][int]$Issue, [ValidateRange(0, 3)][int]$Round = 0)
$task = switch ($Round) {
    0 { "Implement issue #$Issue (if its PR exists and has merge conflicts, rebase it on origin/main first), open its PR, update verify/features/ and prove it with verify/scripts/mlc-verify, mark the PR ready and stop." }
    1 { "Fix round for issue #${Issue}: rebase its PR on origin/main if it conflicts, then read the newest REVIEW and FUNCTIONAL-TEST verdict comments and the failed CI log on the PR (gh pr view --comments, gh run view --log-failed) and fix every finding in them, nothing else. Push and stop." }
    2 { "Second fix round for issue #${Issue}: the previous fix round did not make the PR green. Read every verdict comment and failed CI log on the PR from the start, find why the earlier approach failed, and fix it a different way. Push and stop." }
    3 { "Rebase round for issue #${Issue}: its PR has merge conflicts with main. Rebase it on origin/main, resolve every conflict keeping the intent of both sides, run uv run pytest -q, force-push with lease and stop. Change nothing else." }
}
$prompt = "You are the builder agent (.claude/agents/builder.md). $task Start every GitHub comment you post with [mlc:builder]. Do not wait for CI or reviews."
$labels = ((gh api "repos/{owner}/{repo}/issues/$Issue" | Out-String) | ConvertFrom-Json).labels.name
$model = if ($labels -contains "safety-critical") { "claude-opus-5-5" } else { "claude-sonnet-5-5" }
$cmd ="cd ~/moonlight-control && git fetch -q origin main && (git worktree add -B claude/issue-$Issue ~/mlc-builder-$Issue origin/main 2>/dev/null || true) && git show origin/main:scripts/agents/builder-settings.json > ~/mlc-builder-$Issue.settings.json && cd ~/mlc-builder-$Issue && c= && { ls ~/.claude/projects/-root-mlc-builder-$Issue/*.jsonl >/dev/null 2>&1 && c=--continue || true; } && echo START `$(date +%s) `$c >> ~/mlc-builder-$Issue.log && claude -p '$prompt' `$c --agent builder --model $model --effort medium --max-turns 60 --output-format stream-json --verbose --permission-mode acceptEdits --settings ~/mlc-builder-$Issue.settings.json < /dev/null >> ~/mlc-builder-$Issue.log 2>&1; r=`$?; echo `$r > ~/mlc-builder-$Issue.exit; exit `$r"
Start-Process wsl.exe -ArgumentList '-d', 'Ubuntu-24.04', '-e', 'bash', '-lc', "`"$cmd`"" -WindowStyle Hidden
