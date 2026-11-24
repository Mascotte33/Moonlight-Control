param([int]$Port = 8765)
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

while ($listener.IsListening) {
    $context = $listener.GetContext()
    $path = $context.Request.Url.AbsolutePath
    try {
        if ($path -eq "/refresh" -and $context.Request.HttpMethod -eq "POST") {
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $writer | Out-Null
            Send-Reply $context 200 ([Text.Encoding]::UTF8.GetBytes("ok")) "text/plain"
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
