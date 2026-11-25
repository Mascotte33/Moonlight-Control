import json
import shutil
import stat
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SWITCH = ROOT / "scripts" / "agents" / "ci-runner-switch.ps1"
PWSH = shutil.which("pwsh")
LOCAL = ["self-hosted", "linux", "control"]
VERSION_PROBE = "$PSVersionTable.PSVersion.Major"

FAKE_GH = """#!{python}
import json, os, pathlib, sys
d = pathlib.Path(os.environ["FT_DIR"])
a = sys.argv[1:]
if a[:2] == ["variable", "set"]:
    (d / "var.txt").write_text(a[a.index("--body") + 1])
elif a[:2] == ["run", "list"]:
    print((d / "runs.json").read_text())
elif a[:2] == ["run", "view"]:
    print(json.dumps({{"jobs": [{{"databaseId": 9, "conclusion": "failure", "steps": []}}]}}))
elif a[:1] == ["api"]:
    print("The job was not started because your spending limit needs to be increased.")
elif a[:2] == ["variable", "get"]:
    sys.exit(1)
"""

DRIVER = r"""
param($Dir, $Script, $Mode)
$env:PATH = "$Dir" + [IO.Path]::PathSeparator + $env:PATH
$env:FT_DIR = $Dir
$PSNativeCommandArgumentPassing = $Mode
$state = [pscustomobject]@{}
& $Script -State $state -Send { param($a, $r, $res, $why, $l) Add-Content "$Dir/sent.txt" $res }
"""

needs_pwsh = pytest.mark.skipif(
    PWSH is None or sys.platform == "win32", reason="needs pwsh on a POSIX host"
)


def run_switch(tmp_path, script_text, mode):
    gh = tmp_path / "gh"
    gh.write_text(FAKE_GH.format(python=sys.executable))
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    (tmp_path / "runs.json").write_text(json.dumps([{"databaseId": 5, "createdAt": stamp}]))
    script = tmp_path / "switch.ps1"
    script.write_text(script_text)
    driver = tmp_path / "driver.ps1"
    driver.write_text(DRIVER)
    subprocess.run(  # noqa: S603 - fixed argv, stubbed gh
        [PWSH, "-NoProfile", "-File", str(driver), str(tmp_path), str(script), mode],
        check=True,
        timeout=60,
    )
    return (tmp_path / "var.txt").read_text(), (tmp_path / "sent.txt").read_text().split()


def as_windows_powershell_5(text):
    assert VERSION_PROBE in text
    return text.replace(VERSION_PROBE, "5")


@needs_pwsh
def test_legacy_quoting_reproduces_the_bug_without_the_escape(tmp_path):
    old = SWITCH.read_text().replace(VERSION_PROBE, "99")
    stored, _ = run_switch(tmp_path, old, "Legacy")
    assert stored == "[self-hosted,linux,control]"
    with pytest.raises(json.JSONDecodeError):
        json.loads(stored)


@needs_pwsh
def test_windows_powershell_5_branch_stores_valid_json_under_legacy_quoting(tmp_path):
    stored, sent = run_switch(tmp_path, as_windows_powershell_5(SWITCH.read_text()), "Legacy")
    assert json.loads(stored) == LOCAL
    assert sent == ["INFRA"]


@needs_pwsh
@pytest.mark.parametrize("mode", ["Standard", "Windows"])
def test_pwsh_7_branch_passes_the_labels_unescaped(tmp_path, mode):
    stored, sent = run_switch(tmp_path, SWITCH.read_text(), mode)
    assert json.loads(stored) == LOCAL
    assert sent == ["INFRA"]


@needs_pwsh
def test_escape_is_not_applied_twice_on_pwsh_7(tmp_path):
    stored, _ = run_switch(tmp_path, SWITCH.read_text(), "Standard")
    assert "\\" not in stored


def test_only_the_escaped_body_reaches_gh_variable_set():
    lines = [ln.strip() for ln in SWITCH.read_text().splitlines()]
    sets = [ln for ln in lines if ln.startswith("gh variable set CI_RUNNER")]
    assert sets and all("--body $body" in ln for ln in sets)
    assert any(VERSION_PROBE in ln and "-lt 7" in ln and "-replace" in ln for ln in lines)
