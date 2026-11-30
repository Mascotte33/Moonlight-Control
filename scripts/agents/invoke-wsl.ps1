param([Parameter(Mandatory)][string]$Script, [int]$TimeoutSec = 30)
$info = [Diagnostics.ProcessStartInfo]::new("wsl.exe")
$inner = [Math]::Max(1, $TimeoutSec - 5)
$info.Arguments = "-d Ubuntu-24.04 -e timeout $inner bash -lc `"" + ($Script -replace '"', '\"') + '"'
$info.RedirectStandardOutput = $true
$info.RedirectStandardError = $true
$info.UseShellExecute = $false
$proc = [Diagnostics.Process]::Start($info)
try {
    $out = $proc.StandardOutput.ReadToEndAsync()
    $null = $proc.StandardError.ReadToEndAsync()
    if (-not $proc.WaitForExit($TimeoutSec * 1000)) {
        try { $proc.Kill($true) } catch { try { $proc.Kill() } catch { $null = $_ } }
        return [pscustomobject]@{ ok = $false; reason = "wsl.exe did not finish within $TimeoutSec s"; lines = @() }
    }
    if ($proc.ExitCode -ne 0) { return [pscustomobject]@{ ok = $false; reason = "wsl.exe exited $($proc.ExitCode)"; lines = @() } }
    [pscustomobject]@{ ok = $true; reason = ""; lines = @($out.Result -split "\r?\n" | ForEach-Object { $_.Trim() }) }
}
finally { $proc.Dispose() }
