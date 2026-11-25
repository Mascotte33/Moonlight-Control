import json
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SWITCH = ROOT / "scripts" / "agents" / "ci-runner-switch.ps1"
POWERSHELL = shutil.which("powershell.exe")
LOCAL = '["self-hosted","linux","control"]'

FAKE_GH = r"""
import json, pathlib, sys
d = pathlib.Path(__file__).parent
a = sys.argv[1:]
if a[:2] == ["variable", "set"]:
    (d / "var.txt").write_text(a[a.index("--body") + 1], encoding="utf-8")
elif a[:2] == ["run", "list"]:
    print((d / "runs.json").read_text())
elif a[:2] == ["run", "view"]:
    print(json.dumps({"jobs": [{"databaseId": 9, "conclusion": "failure", "steps": []}]}))
elif a[:1] == ["api"]:
    print("The job was not started because your spending limit needs to be increased.")
elif a[:2] == ["variable", "get"]:
    sys.exit(1)
"""

DRIVER = r"""
param($Dir, $Script)
$env:PATH = "$Dir;$env:PATH"
$state = [pscustomobject]@{}
& $Script -State $state -Send { param($a, $r, $res, $why, $l) Add-Content "$Dir\sent.txt" $res }
"""


@pytest.mark.skipif(sys.platform != "win32" or not POWERSHELL, reason="Windows only")
def test_windows_powershell_stores_the_runner_labels_as_valid_json(tmp_path):
    (tmp_path / "gh.py").write_text(FAKE_GH)
    (tmp_path / "gh.cmd").write_text(f'@"{sys.executable}" "%~dp0gh.py" %*\n')
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    (tmp_path / "runs.json").write_text(json.dumps([{"databaseId": 5, "createdAt": stamp}]))
    driver = tmp_path / "driver.ps1"
    driver.write_text(DRIVER)
    argv = [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(driver)]
    subprocess.run(  # noqa: S603 - fixed argv, stubbed gh
        [*argv, str(tmp_path), str(SWITCH)],
        check=True,
        timeout=60,
    )
    assert json.loads((tmp_path / "var.txt").read_text(encoding="utf-8")) == json.loads(LOCAL)
