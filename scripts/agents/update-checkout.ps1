param([Parameter(Mandatory)]$State, [Parameter(Mandatory)][scriptblock]$Send)
foreach ($key in "checkoutDirty", "checkoutFetchFailed") {
    if (-not ($State.PSObject.Properties.Name -contains $key)) { $State | Add-Member $key $false }
}
$here = (Get-Location).ProviderPath
$top = git rev-parse --show-toplevel 2>$null
if ($LASTEXITCODE -ne 0 -or -not $top -or [IO.Path]::GetFullPath($top) -ne [IO.Path]::GetFullPath($here)) { return }

$fetch = @(git fetch -q origin 2>&1 | ForEach-Object { "$_".Trim() } | Where-Object { $_ })
if ($LASTEXITCODE -ne 0) {
    if (-not $State.checkoutFetchFailed) {
        $State.checkoutFetchFailed = $true
        $reason = if ($fetch) { $fetch[0] } else { "exit $LASTEXITCODE" }
        if ($reason.Length -gt 200) { $reason = $reason.Substring(0, 200) }
        & $Send "postman" "checkout" "FAILED" "git fetch failed: $reason" ""
    }
    return
}

$changed = @(git status --porcelain 2>$null | Where-Object { $_ })
if ($changed.Count -gt 0) {
    if (-not $State.checkoutDirty) {
        $State.checkoutDirty = $true
        $sha = git rev-parse --short HEAD 2>$null
        & $Send "postman" "checkout" "FAILED" "dirty checkout, $($changed.Count) files changed, running $sha not origin/main" ""
    }
    return
}

git switch -q --detach origin/main 2>$null
if ($LASTEXITCODE -eq 0) {
    $State.checkoutDirty = $false
    $State.checkoutFetchFailed = $false
}
