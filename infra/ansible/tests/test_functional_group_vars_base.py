import json
import shutil
import subprocess
from pathlib import Path

import pytest

ANSIBLE = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(
    shutil.which("ansible-inventory") is None, reason="ansible not installed"
)


def host_vars(tmp_path: Path, host_yaml: str) -> dict:
    inventory = tmp_path / "inv.yml"
    inventory.write_text(host_yaml)
    link = tmp_path / "group_vars"
    link.symlink_to(ANSIBLE / "group_vars")
    exe = shutil.which("ansible-inventory")
    out = subprocess.run(  # noqa: S603 - fixed argv, resolved executable
        [exe, "-i", str(inventory), "--host", "w1"],
        cwd=ANSIBLE,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(out.stdout)


def test_laptops_host_gets_bot_account_without_extra_vars(tmp_path):
    inv = "all:\n  children:\n    laptops:\n      hosts:\n        w1:\n"
    assert host_vars(tmp_path, inv)["base_autologin_user"] == "mascotte"


def test_host_level_override_wins_over_group_default(tmp_path):
    inv = (
        "all:\n  children:\n    laptops:\n      hosts:\n        w1:\n"
        "          base_autologin_user: other\n"
    )
    assert host_vars(tmp_path, inv)["base_autologin_user"] == "other"


def test_host_outside_laptops_gets_no_default(tmp_path):
    inv = "all:\n  hosts:\n    w1:\n"
    assert "base_autologin_user" not in host_vars(tmp_path, inv)
