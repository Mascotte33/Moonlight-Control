param([Parameter(Mandatory)]$State, [Parameter(Mandatory)][scriptblock]$Send)
foreach ($key in "checkoutDirty", "checkoutFetchFailed", "checkoutSwitchFailed") {
    if (-not ($State.PSObject.Properties.Name -contains $key)) { $State | Add-Member $key $false }
}
$prefix = git rev-parse --show-prefix 2>$null
if ($LASTEXITCODE -ne 0 -or $prefix) { return }

function Get-Reason($lines, $code) {
    $reason = if ($lines) { $lines[0] -replace '://[^/@\s]+@', '://' } else { "exit $code" }
    if ($reason.Length -gt 200) { $reason = $reason.Substring(0, 200) }
    $reason
}

$fetch = @(git fetch -q origin 2>&1 | ForEach-Object { "$_".Trim() } | Where-Object { $_ })
if ($LASTEXITCODE -ne 0) {
    if (-not $State.checkoutFetchFailed) {
        $State.checkoutFetchFailed = $true
        & $Send "postman" "checkout" "FAILED" "git fetch failed: $(Get-Reason $fetch $LASTEXITCODE)" ""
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

$switch = @(git switch -q --detach origin/main 2>&1 | ForEach-Object { "$_".Trim() } | Where-Object { $_ })
if ($LASTEXITCODE -ne 0) {
    if (-not $State.checkoutSwitchFailed) {
        $State.checkoutSwitchFailed = $true
        & $Send "postman" "checkout" "FAILED" "git switch failed: $(Get-Reason $switch $LASTEXITCODE)" ""
    }
    return
}
$State.checkoutDirty = $false
$State.checkoutFetchFailed = $false
$State.checkoutSwitchFailed = $false
