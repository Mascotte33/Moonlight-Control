import os
import shutil
import subprocess
from pathlib import Path

import pytest

PWSH = shutil.which("pwsh") or shutil.which("powershell")
CI_COLOUR = Path(__file__).resolve().parents[1] / "scripts" / "agents" / "ci-colour.ps1"
SCRIPT = """
function run($conclusion, $started) {
    [pscustomobject]@{
        name = "x"; workflowName = "W"; conclusion = $conclusion; startedAt = $started
    }
}
$checks = @((run "SUCCESS" $env:MLC_SUCCESS_AT), (run "CANCELLED" $env:MLC_CANCELLED_AT))
& $env:MLC_CI_COLOUR -Checks $checks
"""


@pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed")
@pytest.mark.parametrize("zone", ["UTC", "Europe/Warsaw"])
@pytest.mark.parametrize(
    "success_at, cancelled_at, expected",
    [
        ("2026-10-25T00:59:00Z", "2026-10-25T01:05:00Z", "red"),
        ("2026-10-25T01:05:00Z", "2026-10-25T00:59:00Z", "green"),
        ("2026-10-25T02:59:00+02:00", "2026-10-25T02:05:00+01:00", "red"),
        ("2026-10-25T02:05:00+01:00", "2026-10-25T02:59:00+02:00", "green"),
    ],
    ids=[
        "cancelled-is-newer",
        "success-is-newer",
        "offset-cancelled-newer",
        "offset-success-newer",
    ],
)
def test_string_start_times_are_compared_as_instants(zone, success_at, cancelled_at, expected):
    env = os.environ | {
        "TZ": zone,
        "MLC_CI_COLOUR": str(CI_COLOUR),
        "MLC_SUCCESS_AT": success_at,
        "MLC_CANCELLED_AT": cancelled_at,
    }
    out = subprocess.run(  # noqa: S603 - fixed pwsh argv
        [PWSH, "-NoProfile", "-NonInteractive", "-Command", SCRIPT],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == expected
