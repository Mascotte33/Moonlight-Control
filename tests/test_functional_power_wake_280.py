import json
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from mlc.power.inventory import host_vars

ROOT = Path(__file__).resolve().parents[1]

TWO_GROUPS = """\
laptops:
  hosts:
    l1:
      ansible_host: 127.0.0.1
      wol_mac: "aa:bb:cc:dd:ee:01"
canary:
  vars:
    ansible_host: 10.9.9.9
    wol_mac: "aa:bb:cc:dd:ee:99"
  hosts:
    l1: {}
"""

NESTED = """\
all:
  vars:
    wol_mac: "aa:bb:cc:dd:ee:00"
  children:
    laptops:
      vars:
        ansible_host: 10.1.1.1
      hosts:
        l1:
          wol_mac: "aa:bb:cc:dd:ee:01"
        l2: {}
"""


ONE_HOST = """\
laptops:
  hosts:
    l1:
      ansible_host: 127.0.0.1
      wol_mac: "aa:bb:cc:dd:ee:01"
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "inventory.yml"
    path.write_text(text)
    return path


def ansible_host_vars(inventory: Path, host: str) -> dict:
    exe = shutil.which("ansible-inventory") or str(
        Path(sys.executable).parent / "ansible-inventory"
    )
    out = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [exe, "-i", str(inventory), "--host", host],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return json.loads(out.stdout)


def test_host_own_wol_mac_wins_over_another_groups_var(tmp_path):
    found = host_vars(write(tmp_path, TWO_GROUPS), "l1")
    assert found["wol_mac"] == "aa:bb:cc:dd:ee:01"
    assert found["ansible_host"] == "127.0.0.1"


@pytest.mark.parametrize(
    ("text", "host"),
    [(TWO_GROUPS, "l1"), (NESTED, "l1"), (NESTED, "l2")],
    ids=["host-in-two-groups", "nested-l1", "nested-l2"],
)
def test_host_vars_match_what_ansible_reads_from_the_same_inventory(tmp_path, text, host):
    inventory = write(tmp_path, text)
    expected = ansible_host_vars(inventory, host)
    found = host_vars(inventory, host)
    for key in ("wol_mac", "ansible_host"):
        assert found.get(key) == expected.get(key), key


def run_wake(tmp_path: Path, *extra: str, deadline: float) -> tuple[int | None, float]:
    inventory = write(tmp_path, ONE_HOST)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    started = time.monotonic()
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [
            sys.executable,
            "-c",
            "from mlc.power.cli import main; main()",
            "wake",
            "l1",
            "--inventory",
            str(inventory),
            "--broadcast",
            "127.0.0.1",
            "--agent-port",
            str(port),
            *extra,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        rc = proc.wait(timeout=deadline)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        rc = None
    return rc, time.monotonic() - started


def test_wake_with_a_nan_timeout_ends_non_zero_and_does_not_hang(tmp_path):
    rc, _ = run_wake(tmp_path, "--timeout", "nan", deadline=15)
    assert rc is not None, "--timeout nan never exits"
    assert rc != 0
