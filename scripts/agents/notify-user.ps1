param([string]$Title, [string]$Text, [string]$Url)
$q = { param($s) "'" + ("$s" -replace "'", "''") + "'" }
$popup = "if ((New-Object -ComObject WScript.Shell).Popup($(& $q "$Text`n`nOpen it?"), 0, $(& $q $Title), 0x40044) -eq 6) { Start-Process $(& $q $Url) }"
Start-Process powershell -WindowStyle Hidden -ArgumentList "-NoProfile", "-Command", $popup
