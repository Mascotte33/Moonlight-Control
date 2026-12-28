$query = 'query($id: ID!, $status: String!, $endCursor: String) { node(id: $id) { ... on ProjectV2 { field(name: $status) { ... on ProjectV2SingleSelectField { options { name } } } items(first:100, after: $endCursor) { pageInfo { hasNextPage endCursor } nodes { status: fieldValueByName(name: $status) { ... on ProjectV2ItemFieldSingleSelectValue { name } } content { ... on Issue { number title url closedAt labels(first:10) { nodes { name } } } ... on PullRequest { number title url closedAt labels(first:10) { nodes { name } } } } } } } } }'
$snapshot = Join-Path $PSScriptRoot "board-snapshot.ps1"
try {
    $json = gh api graphql --paginate --slurp -f query=$query -f id=PVT_kwHOBhKdj84BtT28 -f status=Status | Out-String
    if ($LASTEXITCODE -ne 0) { throw "gh api graphql exit code $LASTEXITCODE" }
    & $snapshot -Json $json
}
catch { & $snapshot -Failure ([string]$_.Exception.Message) }
