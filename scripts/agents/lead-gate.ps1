param([ValidateSet("check", "save")][string]$Mode = "check")
$state = Join-Path $env:LOCALAPPDATA "moonlight-control"
New-Item -ItemType Directory -Force $state | Out-Null
$seenFile = Join-Path $state "lead-seen.txt"
$lines = @()
$lines += (gh issue list --state open --limit 100 --json number,updatedAt,labels | ConvertFrom-Json) | ForEach-Object { "issue #$($_.number) updated $($_.updatedAt) labels $(($_.labels.name | Sort-Object) -join ',')" }
$lines += (gh pr list --state open --limit 100 --json number,updatedAt,headRefOid,isDraft | ConvertFrom-Json) | ForEach-Object { "PR #$($_.number) updated $($_.updatedAt) head $($_.headRefOid.Substring(0,7)) draft $($_.isDraft)" }
$lines += wsl.exe -e bash -lc "pgrep -af 'claude -p.*--agent builder' | grep -o 'issue #[0-9]\+' | sort -u | sed 's/^/builder running for /'"
$lines = @($lines | Where-Object { $_ } | Sort-Object)
if ($Mode -eq "save") { Set-Content $seenFile $lines; "SAVED"; exit 0 }
$fresh = (Test-Path $seenFile) -and (((Get-Date) - (Get-Item $seenFile).LastWriteTime).TotalHours -lt 24)
$old = if ($fresh) { @(Get-Content $seenFile) } else { @() }
$diff = @(Compare-Object $old $lines | ForEach-Object { if ($_.SideIndicator -eq "=>") { "new: $($_.InputObject)" } else { "gone: $($_.InputObject)" } })
if ($fresh -and $diff.Count -eq 0) { "UNCHANGED" } else { "CHANGED"; $diff }
