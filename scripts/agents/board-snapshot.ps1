param($Json, [string]$Failure = "", [DateTime]$Now = [DateTime]::UtcNow)

$doneWindowHours = 24

$columns = [ordered]@{}
$problem = $Failure
if (-not $problem) {
    try {
        $pages = $Json | ConvertFrom-Json
        $projects = @($pages | ForEach-Object { $_.data.node })
        $project = $projects[0]
        if (-not $project) { throw "project not found" }
        foreach ($o in @($project.field.options)) { $columns[$o.name] = @() }
        foreach ($n in @($projects | ForEach-Object { $_.items.nodes })) {
            if (-not $n.content) { continue }
            $name = if ($n.status -and $n.status.name) { $n.status.name } else { "No Status" }
            if (-not $columns.Contains($name)) { $columns[$name] = @() }
            $closed = if ($n.content.closedAt) { ([DateTime]$n.content.closedAt).ToUniversalTime() } else { $null }
            if ($name -eq "Done" -and $closed -and ($Now.ToUniversalTime() - $closed).TotalHours -gt $doneWindowHours) { continue }
            $columns[$name] += [pscustomobject]@{ number = $n.content.number; title = $n.content.title; url = $n.content.url; labels = @($n.content.labels.nodes | ForEach-Object { $_.name }) }
        }
        if ($projects[-1].items.pageInfo.hasNextPage) { $problem = "board is incomplete, more pages exist" }
    }
    catch { $problem = ([string]$_.Exception.Message -split "`n")[0]; $columns = [ordered]@{} }
}
[pscustomobject]@{
    columns = @($columns.Keys | ForEach-Object { [pscustomobject]@{ name = $_; items = @($columns[$_]) } })
    error   = $problem
    read_at = $(if ($columns.Count) { $Now.ToString("o") } else { $null })
}
