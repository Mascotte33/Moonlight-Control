param([string[]]$Lines)
$line = @($Lines | Where-Object { $_ })[-1]
if (-not $line) { return $null }
($line | ConvertFrom-Json).rate_limit_info
