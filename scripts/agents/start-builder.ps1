param([Parameter(Mandatory)][int]$Issue, [ValidateRange(0, 3)][int]$Round = 0, [ValidateSet("Mascotte33/Moonlight-Control", "Mascotte33/Moonlight")][string]$Repo = "Mascotte33/Moonlight-Control", [ValidateSet("main", "fallback")][string]$Login = "main")
$other = $Repo -eq "Mascotte33/Moonlight"
$ref = if ($other) { "issue Moonlight#$Issue" } else { "issue #$Issue" }
$id = if ($other) { "ml$Issue" } else { "$Issue" }
$newest, $every, $suite = if ($other) { "review comments", "review comment", "the tests its .github/workflows/ci.yml runs" } else { "REVIEW and FUNCTIONAL-TEST verdict comments", "verdict comment", "uv run ruff check . && uv run ruff format --check . && uv run pytest -q -n auto --dist worksteal" }
$skip = if ($other) { "" } else { ", except NON-BLOCKING findings: they are not part of a fix round and become a follow-up issue" }
$task = switch ($Round) {
    0 { "Implement $ref (if its PR exists and has merge conflicts, rebase it on origin/main first), open its PR, update verify/features/ and prove it with verify/scripts/mlc-verify, mark the PR ready and stop." }
    1 { "Fix round for ${ref}: rebase its PR on origin/main if it conflicts, then read the newest $newest and the failed CI log on the PR (gh pr view --comments, gh run view --log-failed) and fix the reason the round started and every finding in them$skip, nothing else. Push and stop." }
    2 { "Second fix round for ${ref}: the previous fix round did not make the PR green. Read every $every and failed CI log on the PR from the start, find why the earlier approach failed, and fix it a different way$skip. Push and stop." }
    3 { "Rebase round for ${ref}: its PR has merge conflicts with main. Rebase it on origin/main, resolve every conflict keeping the intent of both sides, run $suite, force-push with lease and stop. Change nothing else." }
}
$prompt = "You are the builder agent (.claude/agents/builder.md). $task Start every GitHub comment you post with [mlc:builder]. Do not wait for CI or reviews."
if ($Round) { $prompt += " This is a fresh session: the text after this prompt holds the PR, the new $newest and the diff of the last round." }
if ($other) { $prompt += " This issue lives in Mascotte33/Moonlight and your working directory is a worktree of that repository, not of Moonlight-Control. It has no CLAUDE.md, docs/lessons.md, verify/features/ or mlc-verify: skip every step that names them, read its README.md instead, prove the change by running the tests its .github/workflows/ci.yml runs, and put the result in the PR body. The Moonlight-Control hard rules still hold: no comments in code, never skip or weaken a test, every stop, pause or estop path releases all inputs, live_mode stays false, network services bind only to 127.0.0.1 or the Tailscale IP, no secrets in the repo." }
$api = if ($other) { $Repo } else { "{owner}/{repo}" }
$labels = ((gh api "repos/$api/issues/$Issue" | Out-String) | ConvertFrom-Json).labels.name
$model = if ($labels -contains "safety-critical") { "claude-opus-5-6" } else { "claude-sonnet-5-6" }
$tree = "~/mlc-builder-$id"
$add = "(git worktree add -B claude/issue-$Issue $tree origin/main 2>/dev/null || true)"
if ($other) {
    $setup = "{ test -d ~/moonlight/.git || git clone -q https://github.com/$Repo ~/moonlight; } && git -C ~/moonlight-control fetch -q origin main && cd ~/moonlight && git fetch -q origin main && $add && git -C ~/moonlight-control show origin/main:scripts/agents/builder-settings.json > $tree.settings.json && git -C ~/moonlight-control show origin/main:.claude/agents/builder.md > $tree.agent.md && awk 'f > 1; /^---/ { f++ }' $tree.agent.md | jq -Rsc '{builder: {description: .[0:80], prompt: .}}' > $tree.agents.json"
    $agents = " --agents $tree.agents.json"
}
else {
    $setup = "cd ~/moonlight-control && git fetch -q origin main && $add && git show origin/main:scripts/agents/builder-settings.json > $tree.settings.json"
    $agents = ""
}
if ($Round) {
    $show = if ($other) { "git -C ~/moonlight-control show" } else { "git show" }
    $setup += " && mkdir -p $tree.context && $show origin/main:scripts/agents/round-context.py > $tree.context/round-context.py && $show origin/main:scripts/ci/verdict.py > $tree.context/verdict.py"
    $resume = "python3 $tree.context/round-context.py $Repo $Issue $tree.log > $tree.context/prompt.md"
    $stdin = "$tree.context/prompt.md"
}
else {
    $resume = "{ ls ~/.claude/projects/-root-mlc-builder-$id/*.jsonl >/dev/null 2>&1 && c=--continue || true; }"
    $stdin = "/dev/null"
}
$enter, $redact, $settle = if ($Login -eq "fallback") {
    "export CLAUDE_CODE_OAUTH_TOKEN=`$(tr -cd 'A-Za-z0-9_-' < ~/.config/mlc/builder-fallback-token); test `$CLAUDE_CODE_OAUTH_TOKEN && "
    "> >(sed -u -f <(printf 's/%s/[fallback-token]/g' `$CLAUDE_CODE_OAUTH_TOKEN) >> $tree.log) 2>&1"
    "sleep 1; "
}
else { "", ">> $tree.log 2>&1", "" }
$cmd = "$enter$setup && cd $tree && c= && $resume && echo START `$(date +%s) $Login `$c >> $tree.log && PYTEST_XDIST_AUTO_NUM_WORKERS=5 claude -p '$prompt' `$c --agent builder$agents --model $model --effort medium --max-turns 60 --output-format stream-json --verbose --permission-mode acceptEdits --settings $tree.settings.json < $stdin $redact; r=`$?; ${settle}echo `$r > $tree.exit; exit `$r"
Start-Process wsl.exe -ArgumentList '-d', 'Ubuntu-24.04', '-e', 'bash', '-lc', "`"$cmd`"" -WindowStyle Hidden
