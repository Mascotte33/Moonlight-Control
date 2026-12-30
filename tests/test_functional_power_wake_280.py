import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from own_port import closed_port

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
    with closed_port() as port:
        return run_to_deadline(inventory, port, extra, deadline)


def run_to_deadline(inventory, port, extra, deadline):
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


DEEPER_GROUP_WINS_OVER_NAME = """\
all:
  children:
    zgroup:
      vars:
        wol_mac: "aa:bb:cc:dd:ee:0z"
      children:
        agroup:
          vars:
            wol_mac: "aa:bb:cc:dd:ee:0a"
          hosts:
            l1: {}
"""

SAME_DEPTH_LATER_NAME_WINS = """\
bgroup:
  vars:
    wol_mac: "aa:bb:cc:dd:ee:0b"
  hosts:
    l1: {}
agroup:
  vars:
    wol_mac: "aa:bb:cc:dd:ee:0a"
    ansible_host: 10.0.0.1
  hosts:
    l1: {}
"""

GROUP_DECLARED_TOP_AND_NESTED = """\
all:
  vars:
    wol_mac: "aa:bb:cc:dd:ee:00"
  children:
    outer:
      vars:
        wol_mac: "aa:bb:cc:dd:ee:01"
      children:
        inner:
          hosts:
            l1: {}
inner:
  vars:
    wol_mac: "aa:bb:cc:dd:ee:02"
"""

DIAMOND = """\
a:
  vars:
    wol_mac: "aa:bb:cc:dd:ee:0a"
  children:
    b:
      vars:
        wol_mac: "aa:bb:cc:dd:ee:0b"
      children:
        c:
          hosts:
            l1: {}
c:
  vars:
    wol_mac: "aa:bb:cc:dd:ee:0c"
x:
  vars:
    wol_mac: "aa:bb:cc:dd:ee:0f"
  children:
    c: {}
"""

CYCLE = """\
a:
  vars:
    wol_mac: "aa:bb:cc:dd:ee:0a"
  children:
    b:
      vars:
        wol_mac: "aa:bb:cc:dd:ee:0b"
      hosts:
        l1: {}
      children:
        a: {}
"""

OWN_VARS_IN_TWO_GROUPS = """\
g1:
  hosts:
    l1:
      wol_mac: "aa:bb:cc:dd:ee:01"
      ansible_host: 10.0.0.1
g2:
  vars:
    ansible_host: 10.9.9.9
  hosts:
    l1:
      wol_mac: "aa:bb:cc:dd:ee:02"
"""


@pytest.mark.parametrize(
    "text",
    [
        DEEPER_GROUP_WINS_OVER_NAME,
        SAME_DEPTH_LATER_NAME_WINS,
        GROUP_DECLARED_TOP_AND_NESTED,
        DIAMOND,
        CYCLE,
        OWN_VARS_IN_TWO_GROUPS,
    ],
    ids=["depth-over-name", "same-depth-name", "top-and-nested", "diamond", "cycle", "own-in-two"],
)
def test_group_precedence_matches_ansible(tmp_path, text):
    inventory = write(tmp_path, text)
    expected = ansible_host_vars(inventory, "l1")
    found = host_vars(inventory, "l1")
    for key in ("wol_mac", "ansible_host"):
        assert found.get(key) == expected.get(key), key


def test_wake_with_an_overflowing_timeout_exits_2_without_hanging(tmp_path):
    rc, _ = run_wake(tmp_path, "--timeout", "1e999", deadline=15)
    assert rc == 2
