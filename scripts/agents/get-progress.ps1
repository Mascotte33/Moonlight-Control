param([Parameter(Mandatory)][string]$EvidenceDir)

function ConvertTo-WslPath($path) {
    "/mnt/" + $path.Substring(0, 1).ToLower() + ($path.Substring(2) -replace "\\", "/")
}

$empty = [pscustomobject]@{ features = @(); timeline = @() }
$evidence = ConvertTo-WslPath $EvidenceDir
$fetch = ConvertTo-WslPath (Join-Path $PSScriptRoot "fetch-evidence.py")
$snapshot = ConvertTo-WslPath (Join-Path $PSScriptRoot "progress-snapshot.py")

$env:GH_REPO = (gh repo view --json nameWithOwner --jq ".nameWithOwner")
$env:GH_TOKEN = (gh auth token)
$env:WSLENV = "GH_REPO:GH_TOKEN"
try {
    wsl.exe -e python3 $fetch $evidence 2>$null | Out-Null
    $progress = wsl.exe -e python3 $snapshot $evidence 2>$null | Out-String | ConvertFrom-Json
}
catch { $progress = $null }
finally {
    Remove-Item Env:GH_TOKEN, Env:GH_REPO, Env:WSLENV -ErrorAction SilentlyContinue
}
if ($progress) { $progress } else { $empty }
