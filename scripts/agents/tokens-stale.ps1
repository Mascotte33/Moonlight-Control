param($State, [scriptblock]$Send, [long]$Now)
if (-not ($State.PSObject.Properties.Name -contains "tokensStale")) { $State | Add-Member tokensStale $false }
$raw = gh api "repos/{owner}/{repo}/commits?sha=agent-data&path=tokens.jsonl&per_page=1"
if ($LASTEXITCODE -ne 0) { return }
try {
    $last = @(($raw -join "`n") | ConvertFrom-Json -ErrorAction Stop | ForEach-Object { $_ })[0]
    $age = if ($last) { $Now - ([DateTimeOffset]$last.commit.committer.date).ToUnixTimeSeconds() }
}
catch { return }
$exportTimeLimit = 1800
if ($last -and $age -le 86400 + $exportTimeLimit) { $State.tokensStale = $false; return }
if ($State.tokensStale) { return }
$State.tokensStale = $true
$reason = if ($last) { "tokens.jsonl on agent-data is $([Math]::Floor($age / 3600)) h old" } else { "tokens.jsonl is missing on agent-data" }
& $Send "postman" "tokens" "TOKENS-STALE" "$reason; check the Moonlight Control Token Export task and tokens-export.log" ""
