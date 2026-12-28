param([string]$StateDir = (Join-Path $env:LOCALAPPDATA "moonlight-control"), [int]$PollSeconds = 30, [int]$HeartbeatMinutes = 30)
$inbox = Join-Path $StateDir "inbox"
$done = Join-Path $inbox "done"
New-Item -ItemType Directory -Force $done | Out-Null
$dbFile = Join-Path $StateDir "postman.json"
function Test-Paused { (Test-Path $dbFile) -and ((Get-Content $dbFile -Raw | ConvertFrom-Json).pausedUntil -gt [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) }
function Start-QueueRead {
    $info = New-Object System.Diagnostics.ProcessStartInfo "gh", 'api "repos/Mascotte33/Moonlight-Control/issues?labels=agent-ready&state=open&per_page=100"'
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    try { $process = [System.Diagnostics.Process]::Start($info) } catch { return @{ Process = $null } }
    @{ Process = $process; Out = $process.StandardOutput.ReadToEndAsync(); Err = $process.StandardError.ReadToEndAsync(); Deadline = (Get-Date).AddSeconds(20) }
}
function Stop-QueueRead($Read) { if ($Read.Process -and -not $Read.Process.HasExited) { try { $Read.Process.Kill() } catch { return } } }
function Get-QueueState($Read) {
    if (-not $Read.Process) { return $true }
    if (-not ($Read.Process.HasExited -and $Read.Out.IsCompleted)) {
        if ((Get-Date) -lt $Read.Deadline) { return $null }
        Stop-QueueRead $Read
        return $true
    }
    try {
        if ($Read.Process.ExitCode -ne 0 -or -not $Read.Out.Result.Trim()) { return $true }
        $issues = ConvertFrom-Json $Read.Out.Result -ErrorAction Stop
        return @($issues | Where-Object { $_.labels.name -notcontains "in-progress" }).Count -gt 0
    } catch { return $true }
}
$beat = (Get-Date).AddMinutes($HeartbeatMinutes)
$read = $null
while (-not (Get-ChildItem $inbox -Filter *.msg) -or (Test-Paused)) {
    if (-not $read -and (Get-Date) -ge $beat -and -not (Test-Paused)) { $read = Start-QueueRead }
    if ($read) {
        $queued = Get-QueueState $read
        if ($null -ne $queued) {
            if (-not (Test-Paused)) {
                if ($queued) { "postman | lead | HEARTBEAT | no messages for $HeartbeatMinutes min, check the board |"; exit 0 }
                $beat = (Get-Date).AddMinutes($HeartbeatMinutes)
            }
            $read = $null
        }
    }
    Start-Sleep $PollSeconds
}
if ($read) { Stop-QueueRead $read }
Get-ChildItem $inbox -Filter *.msg | Sort-Object Name | ForEach-Object {
    Get-Content $_.FullName
    Move-Item $_.FullName $done -Force
}
