param([int]$Port = 8765, [ValidateRange(1, 86400)][int]$RefreshLimitSeconds = 300)
$state = Join-Path $env:LOCALAPPDATA "moonlight-control"
$writer = Join-Path $PSScriptRoot "write-panel.ps1"
$types = @{ ".html" = "text/html; charset=utf-8"; ".js" = "text/javascript; charset=utf-8"; ".json" = "application/json; charset=utf-8" }
$listener = New-Object Net.HttpListener
$listener.Prefixes.Add("http://127.0.0.1:$Port/")
$listener.Start()

function Send-Reply($context, [int]$status, [byte[]]$body, $type) {
    $context.Response.StatusCode = $status
    if ($type) { $context.Response.ContentType = $type }
    $context.Response.Headers["Cache-Control"] = "no-store"
    $context.Response.Headers["X-Content-Type-Options"] = "nosniff"
    $context.Response.OutputStream.Write($body, 0, $body.Length)
    $context.Response.Close()
}

$shell = (Get-Process -Id $PID).Path
$refresh = $null
$waiting = @()
$next = $listener.GetContextAsync()
while ($listener.IsListening) {
    if ($refresh -and -not $refresh.HasExited -and ((Get-Date) - $refresh.StartTime).TotalSeconds -gt $RefreshLimitSeconds) {
        if (Get-Command taskkill -ErrorAction Ignore) { taskkill /T /F /PID $refresh.Id | Out-Null } else { $refresh.Kill($true) }
    }
    if ($refresh -and $refresh.HasExited) {
        $status, $text = if ($refresh.ExitCode -eq 0) { 200, "ok" } else { 500, "refresh failed" }
        foreach ($caller in $waiting) {
            try { Send-Reply $caller $status ([Text.Encoding]::UTF8.GetBytes($text)) "text/plain" } catch { $caller.Response.Abort() }
        }
        $refresh = $null
        $waiting = @()
    }
    if (-not $next.Wait(250)) { continue }
    $context = $next.Result
    $next = $listener.GetContextAsync()
    $path = $context.Request.Url.AbsolutePath
    try {
        if ($path -eq "/refresh" -and $context.Request.HttpMethod -eq "POST") {
            if (-not $refresh) {
                $refresh = Start-Process $shell -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$writer`"" -NoNewWindow -PassThru -ErrorAction Stop
                $null = $refresh.Handle # Windows PowerShell loses ExitCode unless the handle is opened while the process runs
            }
            $waiting += $context
            continue
        }
        if ($path -match '^/evidence/pr-\d+/[\w.-]+/[\w.-]+\.png$' -and $path -notmatch '\.\.') {
            $shot = Join-Path $state ($path.TrimStart("/") -replace "/", "\")
            if (Test-Path $shot) { Send-Reply $context 200 ([IO.File]::ReadAllBytes($shot)) "image/png" }
            else { Send-Reply $context 404 ([Text.Encoding]::UTF8.GetBytes("not found")) "text/plain" }
            continue
        }
        $name = [IO.Path]::GetFileName($path)
        if ($name -eq "") { $name = "panel.html" }
        $file = Join-Path $state $name
        if ($types.ContainsKey([IO.Path]::GetExtension($name)) -and (Test-Path $file)) {
            Send-Reply $context 200 ([IO.File]::ReadAllBytes($file)) $types[[IO.Path]::GetExtension($name)]
        }
        else { Send-Reply $context 404 ([Text.Encoding]::UTF8.GetBytes("not found")) "text/plain" }
    }
    catch { Send-Reply $context 500 ([Text.Encoding]::UTF8.GetBytes("$_")) "text/plain" }
}
