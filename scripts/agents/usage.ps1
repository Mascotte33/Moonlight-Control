$line = wsl.exe -d Ubuntu-24.04 -e bash -lc "grep -h '\`"type\`":\`"rate_limit_event\`"' ~/mlc-*.log 2>/dev/null | tail -1"
if (-not $line) { return $null }
($line | ConvertFrom-Json).rate_limit_info
