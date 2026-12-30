import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "ci" / "verdict.py"
VERDICT_PS1 = ROOT / "scripts" / "agents" / "verdict.ps1"
HEAD = "c" * 40
BOM = b"\xef\xbb\xbf"
PWSH = shutil.which("pwsh")


def comments(body, login="claude[bot]"):
    return [{"body": body, "user": {"login": login}, "created_at": "2026-12-30T10:00:00Z"}]


def run(argv, data):
    return subprocess.run(  # noqa: S603 - fixed script path
        [sys.executable, str(SCRIPT), *argv], input=data, capture_output=True, check=False
    )


@pytest.mark.parametrize(
    "kind,tag,marker,value",
    [
        ("review", "REVIEW", "reviewed-sha", "CHANGES-REQUESTED"),
        ("test", "FUNCTIONAL-TEST", "tested-sha", "FAIL"),
    ],
)
def test_bom_with_crlf_as_windows_pipes_it_reads_the_refusing_verdict(kind, tag, marker, value):
    data = json.dumps(comments(f"{tag}: {value}\n<!-- {marker}: {HEAD} -->")).encode()
    for piped in (data, BOM + data + b"\r\n"):
        result = run([kind, HEAD], piped)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {"value": value}


def ps1_verdict(tmp_path, kind, body, preamble):
    probe = tmp_path / "probe.ps1"
    probe.write_text(
        "param($Module, $Body, $Kind, $Sha, [int]$Preamble)\n"
        "$OutputEncoding = [Text.UTF8Encoding]::new([bool]$Preamble)\n"
        "$py = @(Get-Command python3 -CommandType Application)[0].Source\n"
        "$seen = 'x' | & $py -c 'import sys; print(sys.stdin.buffer.read(3).hex())'\n"
        "$c = @([pscustomobject]@{ body = $Body; user = @{ login = 'claude[bot]' }; "
        "created_at = '2026-12-30T10:00:00Z' })\n"
        "$v = & $Module -Comments $c -Kind $Kind -Shas @($Sha)\n"
        '"$seen|$v"\n',
        encoding="utf-8",
    )
    result = subprocess.run(  # noqa: S603 - fixed script path
        [PWSH, "-NoProfile", "-File", str(probe), str(VERDICT_PS1), body, kind, HEAD, preamble],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip().split("|")


@pytest.mark.skipif(PWSH is None, reason="pwsh is not installed")
@pytest.mark.parametrize(
    "kind,tag,marker,value",
    [
        ("review", "REVIEW", "reviewed-sha", "APPROVE"),
        ("test", "FUNCTIONAL-TEST", "tested-sha", "PASS"),
    ],
)
def test_verdict_ps1_reads_a_verdict_when_powershell_pipes_a_bom(
    tmp_path, kind, tag, marker, value
):
    body = f"{tag}: {value}\n<!-- {marker}: {HEAD} -->"
    seen, found = ps1_verdict(tmp_path, kind, body, "1")
    assert seen.startswith("efbbbf"), "precondition: PowerShell must pipe a preamble"
    assert found == value


@pytest.mark.skipif(PWSH is None, reason="pwsh is not installed")
def test_verdict_ps1_still_reports_invalid_for_an_unknown_value_behind_a_bom(tmp_path):
    seen, found = ps1_verdict(tmp_path, "review", f"REVIEW: LGTM\nreviewed-sha: {HEAD}", "1")
    assert seen.startswith("efbbbf")
    assert found == "INVALID"
