import shutil
import subprocess
from pathlib import Path

import pytest
from postman_helpers import AGENTS, PWSH

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

TASKS = {
    "panel": ("Moonlight Control Panel", "write-panel.ps1"),
    "postman": ("Moonlight Control Postman", "postman.ps1"),
    "tokens": ("Moonlight Control Token Export", "run-tokens.ps1"),
    "wsl": ("Moonlight Control WSL", "keep-wsl.ps1"),
    "watchdog": ("Moonlight Control Watchdog", "watchdog.ps1"),
}
FULL = r"C:\WINDOWS\System32\wscript.exe"


def reinstalled(tmp_path: Path, odd: str, execute: str, script: str | None = None) -> list[str]:
    shutil.copy(AGENTS / "ensure-agent-tasks.ps1", tmp_path)
    log = tmp_path / "installed.txt"
    for name in TASKS:
        (tmp_path / f"install-{name}-task.ps1").write_text(f"Add-Content '{log}' '{name}'\n")
    rows = []
    for name, (task, own_script) in TASKS.items():
        program = execute if name == odd else FULL
        argument = script if name == odd and script else own_script
        rows.append(f"'{task}' = @('{program}', '{argument}')")
    command = (
        f"$tasks = @{{ {'; '.join(rows)} }}; "
        "function Get-ScheduledTask { param($TaskName, $ErrorAction) $t = $tasks[$TaskName]; "
        "[pscustomobject]@{ Actions = @([pscustomobject]@{ Execute = $t[0]; "
        "Arguments = $t[1] }) } }; "
        "function New-Object { $s = [pscustomobject]@{}; $s | Add-Member ScriptMethod "
        f"CreateShortcut {{ [pscustomobject]@{{ TargetPath = '{FULL}'; "
        "Arguments = 'open-panel.ps1' } } -PassThru }; "
        f"& '{tmp_path / 'ensure-agent-tasks.ps1'}'"
    )
    subprocess.run(  # noqa: S603 - fixed argv, stubbed tasks
        [PWSH, "-NoProfile", "-Command", command], check=True, capture_output=True, timeout=60
    )
    return log.read_text().split() if log.exists() else []


@pytest.mark.parametrize("name", list(TASKS))
def test_every_task_accepts_a_full_wscript_path_in_any_case(tmp_path, name):
    assert reinstalled(tmp_path, name, r"c:\windows\system32\WSCRIPT.EXE") == []


@pytest.mark.parametrize("name", list(TASKS))
def test_only_the_task_running_another_program_is_repaired(tmp_path, name):
    program = r"C:\WINDOWS\System32\cscript.exe"
    assert reinstalled(tmp_path, name, program) == [name]


@pytest.mark.parametrize(
    "program",
    ["notwscript.exe", r"C:\tools\evilwscript.exe", "wscript.exe.bak", r"C:\wscript.exe\a.exe"],
)
def test_a_lookalike_program_name_is_repaired(tmp_path, program):
    assert reinstalled(tmp_path, "watchdog", program) == ["watchdog"]


def test_a_full_wscript_path_with_the_wrong_script_is_repaired(tmp_path):
    assert reinstalled(tmp_path, "watchdog", FULL, "other.ps1") == ["watchdog"]
