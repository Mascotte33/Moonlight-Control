param([Parameter(Mandatory)][string]$Head)
foreach ($workflow in "functional-test.yml", "review.yml") {
    $raw = gh run list --workflow $workflow --limit 100 --json status,conclusion,displayTitle
    if ($LASTEXITCODE -ne 0) {
        [pscustomobject]@{ status = "unknown" }
        continue
    }
    $mine = @($raw | ConvertFrom-Json | ForEach-Object { $_ } | Where-Object { "$($_.displayTitle)".EndsWith(" $Head") })
    $live = @($mine | Where-Object { $_.status -ne "completed" })
    @($live) + @($mine | Where-Object { $_.conclusion -ne "skipped" }) | Select-Object -First 1
}
