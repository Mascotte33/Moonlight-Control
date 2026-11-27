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
$previousWslEnv = $env:WSLENV
$env:WSLENV = if ($previousWslEnv) { "${previousWslEnv}:GH_REPO:GH_TOKEN" } else { "GH_REPO:GH_TOKEN" }
$errorLog = Join-Path (Split-Path $EvidenceDir) "progress-errors.log"
try {
    wsl.exe -d Ubuntu-24.04 -e python3 $fetch $evidence 2>$errorLog | Out-Null
    $progress = wsl.exe -d Ubuntu-24.04 -e python3 $snapshot $evidence 2>>$errorLog | Out-String | ConvertFrom-Json
}
catch { $progress = $null }
finally {
    Remove-Item Env:GH_TOKEN, Env:GH_REPO -ErrorAction SilentlyContinue
    $env:WSLENV = $previousWslEnv
}
if ($progress) { $progress } else { $empty }
