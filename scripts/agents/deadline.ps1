param([int]$Seconds, [string]$Inbox)
$watch = [PowerShell]::Create()
[void]$watch.AddScript({
        param($seconds, $inbox, $own)
        Start-Sleep -Seconds $seconds
        $name = "{0}-run.msg" -f (Get-Date -Format "yyyyMMdd-HHmmss-fff")
        Set-Content (Join-Path $inbox $name) "postman | run | STALLED | pass still running after $seconds s, ended | "
        if ($env:OS -eq "Windows_NT") {
            Get-CimInstance Win32_Process -Filter "ParentProcessId=$own AND Name<>'wsl.exe' AND Name<>'conhost.exe'" | ForEach-Object { taskkill.exe /T /F /PID $_.ProcessId }
        }
        (Get-Process -Id $own).Kill()
    }).AddArgument($Seconds).AddArgument($Inbox).AddArgument($PID)
[void]$watch.BeginInvoke()
