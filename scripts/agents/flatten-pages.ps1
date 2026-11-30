param([Parameter(Mandatory)][string]$Json)
function Expand-Node($node) {
    if ($node -is [System.Array]) { foreach ($item in $node) { Expand-Node $item } }
    elseif ($null -ne $node) { $node }
}
Expand-Node (ConvertFrom-Json $Json)
