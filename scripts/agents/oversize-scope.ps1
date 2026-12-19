param([string]$Body)
$section = [regex]::Match($Body, "(?ims)^## Files\b.*?(?=^## |\z)").Value
$paths = @($section -split "\r?\n" | Where-Object { $_ -match "^\s*[-*]\s+\S" } | ForEach-Object { ($_ -replace "^\s*[-*]\s+", "").Trim("`t `` ").Replace("\", "/") -replace "^\./", "" })
$code = @($paths | Where-Object { $_ -match "^(scripts|src)/" }).Count -gt 0
$role = @($paths | Where-Object { $_ -match "^infra/ansible/roles/" }).Count -gt 0
if ($code -and $role) { "## Files lists both script/src paths and an infra/ansible/roles/ path; ask the Lead to split it" }
elseif ($paths.Count -gt 8) { "## Files lists $($paths.Count) files, more than 8; ask the Lead to split it" }
