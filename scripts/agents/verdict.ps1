param($Comments, [string]$Kind, [string[]]$Shas)
$py = @(Get-Command python, python3 -CommandType Application -ErrorAction SilentlyContinue)[0].Source
$module = Join-Path (Split-Path $PSScriptRoot) "ci/verdict.py"
$marker = if ($Kind -eq "test") { "tested-sha" } else { "reviewed-sha" }
$fallback = if ($Kind -eq "test") { "tester-fallback-sha" } else { "reviewer-fallback-sha" }
$json = ConvertTo-Json -Depth 4 -Compress -InputObject @($Comments | ForEach-Object {
        @{ body = ("$($_.body)" -replace "$fallback`: ", "$marker`: "); user = @{ login = "$($_.user.login)" }; created_at = $(if ($_.created_at -is [datetime]) { $_.created_at.ToUniversalTime().ToString("o") } else { "$($_.created_at)" }) }
    })
foreach ($sha in @($Shas | Where-Object { $_ })) {
    $out = $json | & $py $module $Kind $sha
    if ($LASTEXITCODE -ne 0) { return "INVALID" }
    $value = ($out | ConvertFrom-Json).value
    if ($value) { return $value }
}
$null
