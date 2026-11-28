$query = 'query { node(id:"PVT_kwHOBhKdj84BtT28") { ... on ProjectV2 { field(name:"Status") { ... on ProjectV2SingleSelectField { options { name } } } items(first:100) { pageInfo { hasNextPage } nodes { status: fieldValueByName(name:"Status") { ... on ProjectV2ItemFieldSingleSelectValue { name } } content { ... on Issue { number title url labels(first:10) { nodes { name } } } ... on PullRequest { number title url labels(first:10) { nodes { name } } } } } } } } }'
$snapshot = Join-Path $PSScriptRoot "board-snapshot.ps1"
try {
    $json = gh api graphql -f query=$query | Out-String
    if ($LASTEXITCODE -ne 0) { throw "gh api graphql exit code $LASTEXITCODE" }
    & $snapshot -Json $json
}
catch { & $snapshot -Failure ([string]$_.Exception.Message) }
