from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
VERIFY = REPO / "verify" / "scripts" / "mlc-verify"
PUBLISHED = [
    {
        "Service": "alertmanager",
        "Publishers": [
            {"URL": "127.0.0.1", "TargetPort": 9093, "PublishedPort": 9093, "Protocol": "tcp"},
            {"URL": "", "TargetPort": 9094, "PublishedPort": 0, "Protocol": "tcp"},
        ],
    },
    {"Service": "hub-relay", "Publishers": None},
]
STUB = """#!{python}
import sys
args = sys.argv[1:]
open({calls!r}, "a").write(" ".join(args) + "\\n")
if "up" in args:
    sys.exit({up_exit})
if "ps" in args:
    sys.stdout.write({rows!r})
"""


@pytest.mark.skipif(
    shutil.which("systemd-socket-activate") is None, reason="systemd-socket-activate is missing"
)
@pytest.mark.parametrize(
    ("up_exit", "rows"),
    [(1, PUBLISHED), (1, []), (0, [])],
    ids=["up-failed-but-listed", "up-failed", "up-ok-but-not-published"],
)
def test_no_alert_is_posted_to_an_alertmanager_the_check_did_not_start(
    tmp_path, up_exit, rows
) -> None:
    calls = tmp_path / "calls.txt"
    stub = tmp_path / "docker"
    lines = "\n".join(json.dumps(row) for row in rows)
    stub.write_text(
        STUB.format(python=sys.executable, calls=str(calls), up_exit=up_exit, rows=lines)
    )
    stub.chmod(0o755)
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, str(VERIFY), "hub-relay", "stub"],
        env=os.environ | {"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    output = done.stdout + done.stderr
    assert done.returncode == 1, output
    assert "FAIL  only Alertmanager is published, on 127.0.0.1" in done.stdout, output
    assert "firing:" not in done.stdout
    assert "resolved:" not in done.stdout
    assert "Traceback" not in done.stderr, output
    assert calls.read_text().splitlines()[-1].endswith("down -v")
