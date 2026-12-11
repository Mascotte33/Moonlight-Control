param([string]$Body)
$sections = [regex]::Matches($Body, "(?ims)^## Files\b.*?(?=^## |\z)")
@($sections | Where-Object { $_.Value -match "(?<![\w.-])\.claude[\\/]" }).Count -gt 0
