param([Parameter(Mandatory)]$State, [Parameter(Mandatory)][long]$Token, [scriptblock]$Send)
$State.logins.refused = $Token
& $Send "postman" "usage" "FAILED" "the fallback login was refused, renew its token with claude setup-token; builders wait for the main login" ""
