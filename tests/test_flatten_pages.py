import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "agents" / "flatten-pages.ps1"
POSTMAN = ROOT / "scripts" / "agents" / "postman.ps1"
PWSH = shutil.which("pwsh")

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


def ids(pages):
    each = "ForEach-Object { [DateTime]$_.created_at | Out-Null; $_.id }"
    script = f"& '{SCRIPT}' -Json '{json.dumps(pages)}' | {each}"
    out = subprocess.run(  # noqa: S603 - fixed pwsh argv built from test data
        [PWSH, "-NoProfile", "-Command", script], capture_output=True, text=True, check=True
    )
    return out.stdout.split()


def comment(i):
    return {"id": i, "created_at": "2026-11-24T10:00:00Z"}


def test_single_page_is_flattened():
    assert ids([[comment(1), comment(2)]]) == ["1", "2"]


def test_several_pages_are_flattened():
    assert ids([[comment(1)], [comment(2), comment(3)], [comment(4)]]) == ["1", "2", "3", "4"]


def test_empty_pages_give_nothing():
    assert ids([[], []]) == []


def test_postman_uses_flatten_script_not_one_level_unroll():
    text = POSTMAN.read_text()
    assert "flatten-pages.ps1" in text
    assert "--slurp" in text
    assert "ConvertFrom-Json | ForEach-Object { $_ } | Where-Object { [DateTime]" not in text
