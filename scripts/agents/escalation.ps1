param(
    [Parameter(Mandatory, ParameterSetName = "pr")]$Pr,
    [Parameter(Mandatory, ParameterSetName = "exit")][string]$ExitCode,
    $State,
    [string]$Issue,
    [switch]$FromBuilder,
    [switch]$Running,
    [hashtable]$Facts = @{},
    [long]$Now = 0
)
$set = [ordered]@{}
$actions = [System.Collections.Generic.List[object]]::new()

function Add-Action($do, $extra = @{}) {
    $a = [ordered]@{ do = $do }
    foreach ($k in $extra.Keys) { $a[$k] = $extra[$k] }
    $actions.Add([pscustomobject]$a)
}

function Add-Message($ref, $result, $reason) { Add-Action "message" @{ ref = $ref; result = $result; reason = $reason } }

function Out-Decision($need = $null) { [pscustomobject]@{ set = [pscustomobject]$set; actions = @($actions); need = $need } }

function Step-Rung($why) {
    $rung = [int]$State.rung + 1
    $set.rung = $rung
    if ($rung -le 2) { Add-Action "start-builder" @{ round = $rung }; return }
    $ask = if ($rung -eq 3) { "rung 3: split the issue into smaller ones and close the PR" } else { "rung 4: label blocked, write a lesson, continue the plan" }
    $ref = if ($Issue -match '^ml(\d+)$') { "issue Moonlight#$($Matches[1])" } else { "issue #$Issue" }
    Add-Message $ref "FAILED" "$why; $ask"
}

function Get-GreenAt {
    $at = @($Pr.checks | Where-Object { $_.workflowName -eq "CI" -and $_.completedAt } | ForEach-Object { ([DateTimeOffset]$_.completedAt).ToUnixTimeSeconds() } | Sort-Object)[-1]
    if ($at) { $at } else { [long]$Pr.headAt }
}

function Test-AiBusy {
    $live = @($Facts.aiRuns | Where-Object { $_ -and $_.status -ne "completed" })
    if ($ci -eq "green" -and $live.status -contains "unknown" -and $State.unknownHead -ne $head -and $Now - (Get-GreenAt) -gt 1800) {
        $set.unknownHead = $head
        Add-Message $prRef "STALLED" "AI runs cannot be listed 30 min after CI went green, nothing rerun"
    }
    $live.Count -gt 0
}

if ($PSCmdlet.ParameterSetName -eq "exit") {
    if ($ExitCode -eq "0") {
        $set.crashes = 0
        Add-Action "finished"
        return Out-Decision
    }
    $crashes = [int]$State.crashes + 1
    if ($crashes -eq 1) {
        $set.crashes = 1
        Add-Action "start-builder" @{ round = [Math]::Min([int]$State.rung, 2) }
        return Out-Decision
    }
    $set.crashes = 0
    Step-Rung "builder crashed twice (exit $ExitCode)"
    return Out-Decision
}

if ($Pr.draft) { return Out-Decision }
$head = $Pr.head
$prRef = "PR #$($Pr.number)"
$ci = & (Join-Path $PSScriptRoot "ci-colour.ps1") -Checks $Pr.checks -Workflow "CI"
$review = $Pr.review
$test = $Pr.test
$verdictMissing = -not $review -or -not $test
$conflict = $Pr.mergeable -eq "CONFLICTING"
$red = $ci -eq "red" -or $conflict -or $review -eq "CHANGES-REQUESTED" -or $test -eq "FAIL"
$passed = $review -eq "APPROVE" -and $test -in "PASS", "SKIPPED"
$green = $ci -eq "green" -and -not $conflict -and $passed
$held = @($Pr.labels) -contains "needs-human"

if ($green -and -not $held) {
    Add-Action "followup"
    Add-Action "merge"
    return Out-Decision
}

if ("INVALID" -in $review, $test) {
    if ($State.invalidHead -ne $head) {
        $set.invalidHead = $head
        Add-Message $prRef "STALLED" "a verdict comment has a value verdict.py does not allow"
    }
    return Out-Decision
}

if ($Facts.ContainsKey("updated")) {
    if ($Facts.updated) { return Out-Decision }
}
else {
    $due = $passed -and -not $held -and -not $conflict -and $ci -ne "running"
    if ($due -and -not $Running -and $State.updatedHead -ne $head) {
        if (-not $Facts.ContainsKey("behind")) { return Out-Decision "behind" }
        $behind = "$($Facts.behind)".Trim()
        if ($behind -match '^\d+$' -and [int]$behind -gt 0) {
            $set.updatedHead = $head
            Add-Action "update-branch"
            return Out-Decision "updated"
        }
    }
}

if (-not $red) {
    $infra = @(if ($test -eq "INFRA") { "tester" }; if ($review -eq "INFRA") { "reviewer" })
    if ($infra) {
        if ($State.infraHead -ne $head -or -not $State.infraAt) {
            if ($verdictMissing) {
                if (-not $Facts.ContainsKey("aiRuns")) { return Out-Decision "aiRuns" }
                if (Test-AiBusy) { return Out-Decision }
            }
            $set.infraHead = $head
            $set.infraAt = $Now
            Add-Action $(if ($test -eq "INFRA") { "rerun-tester" } else { "rerun-ci" })
        }
        elseif ($Now - $State.infraAt -gt 1800 -and $State.rerunHead -ne $head) {
            $set.rerunHead = $head
            Add-Message $prRef "STALLED" "$($infra -join ' and ') rerun gave no verdict 30 min later"
        }
        return Out-Decision
    }
    $old = $Now - [long]$Pr.headAt -gt 1800
    if ($ci -eq "green" -and $verdictMissing -and $State.rerunHead -ne $head) {
        if (-not $Facts.ContainsKey("aiRuns")) { return Out-Decision "aiRuns" }
        if (Test-AiBusy) { return Out-Decision }
        if (@($Facts.aiRuns | Where-Object { $_ }).Count -eq 2 -or $Now - (Get-GreenAt) -gt 1800) {
            $set.rerunHead = $head
            Add-Action "rerun-ci"
            Add-Message $prRef "STALLED" "CI green but no verdict, CI rerun"
        }
    }
    if ($ci -eq "none" -and $old -and $State.noCiHead -ne $head) {
        $set.noCiHead = $head
        Add-Message $prRef "STALLED" "no CI run 30 min after the head"
    }
    return Out-Decision
}

if ($Running -or $State.handledHead -eq $head) { return Out-Decision }
$set.handledHead = $head
$why = @(if ($ci -eq "red") { "CI red" }; if ($conflict) { "merge conflict" }; if ($review -eq "CHANGES-REQUESTED") { "REVIEW: CHANGES-REQUESTED" }; if ($test -eq "FAIL") { "FUNCTIONAL-TEST: FAIL" }) -join ", "
if ($FromBuilder -and $why -eq "merge conflict") { Add-Action "start-builder" @{ round = 3 } }
elseif ($FromBuilder) { Step-Rung $why }
else { Add-Message $prRef "FAILED" "$why; your branch, fix it yourself" }
Out-Decision
