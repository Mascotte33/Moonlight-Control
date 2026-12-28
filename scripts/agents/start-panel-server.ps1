param([int]$Port = 8765)
if ($env:OS -ne "Windows_NT") { exit 0 }
$client = New-Object Net.Sockets.TcpClient
try { $client.Connect("127.0.0.1", $Port); $up = $true } catch { $up = $false } finally { $client.Close() }
if ($up) { exit 0 }
Start-Process wscript.exe -ArgumentList "`"$(Join-Path $PSScriptRoot "run-hidden.vbs")`"", "`"$(Join-Path $PSScriptRoot "serve-panel.ps1")`""
Start-Sleep -Seconds 2
