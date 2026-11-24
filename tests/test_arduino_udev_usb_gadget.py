import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
ANSIBLE = REPO / "infra" / "ansible"
BIN = Path(sys.executable).parent
LINK = Path("/dev/moonlight-arduino")
UDC = "usbip-vudc.0"

pytestmark = pytest.mark.skipif(
    os.environ.get("MLC_USB_GADGET_TESTS") != "1",
    reason="needs root, usbip-vudc/vhci-hcd/g_serial modules, and changes the host; "
    "set MLC_USB_GADGET_TESTS=1 on a throwaway machine",
)


def root(*cmd: str, check: bool = True, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["sudo", "-n", *cmd],  # noqa: S607 - system sudo
        capture_output=True,
        text=True,
        check=check,
        cwd=cwd,
    )


def unplug() -> None:
    root("usbip", "detach", "-p", "00", check=False)
    root("udevadm", "settle")
    time.sleep(1)
    root("modprobe", "-r", "g_serial", check=False)


def plug(vendor: str, product: str) -> Path:
    unplug()
    root("modprobe", "g_serial", f"idVendor=0x{vendor}", f"idProduct=0x{product}")
    root("usbip", "attach", "-r", "127.0.0.1", "-d", UDC)
    for _ in range(50):
        root("udevadm", "settle")
        ttys = sorted(Path("/dev").glob("ttyACM*"))
        if ttys:
            return ttys[0]
        time.sleep(0.2)
    raise AssertionError(f"no ttyACM appeared for {vendor}:{product}")


def properties(device: str) -> dict[str, str]:
    out = root("udevadm", "info", "-q", "property", device).stdout
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def systemctl(query: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["systemctl", query, "ModemManager.service"],  # noqa: S607 - system systemctl
        capture_output=True,
        text=True,
    ).stdout.strip()


def apply_role() -> subprocess.CompletedProcess:
    return root(
        str(BIN / "ansible-playbook"),
        "-i",
        "localhost,",
        "-c",
        "local",
        "-e",
        "target=localhost",
        "-e",
        "ansible_python_interpreter=/usr/bin/python3",
        "arduino_udev.yml",
        check=False,
        cwd=ANSIBLE,
    )


@pytest.fixture(scope="module")
def usb_host():
    for module in ("usbip-vudc", "vhci-hcd", "cdc_acm"):
        root("modprobe", module)
    root("usbipd", "--device", "-D")
    time.sleep(1)
    plug("2341", "8036")
    first = apply_role()
    second = apply_role()
    yield first, second
    unplug()
    root("pkill", "-x", "usbipd", check=False)


def test_role_applies_then_is_idempotent_with_a_leonardo_plugged_in(usb_host):
    first, second = usb_host
    assert first.returncode == 0, first.stdout + first.stderr
    assert second.returncode == 0, second.stdout + second.stderr
    assert "changed=0" in second.stdout


def test_retrigger_links_the_leonardo_that_was_already_plugged_in(usb_host):
    assert LINK.resolve().name.startswith("ttyACM")
    assert properties(str(LINK))["ID_MM_DEVICE_IGNORE"] == "1"


def test_modemmanager_is_masked_and_stopped(usb_host):
    assert (systemctl("is-enabled"), systemctl("is-active")) == ("masked", "inactive")


@pytest.mark.parametrize(
    ("vendor", "product", "linked", "ignored"),
    [
        ("2341", "8036", True, True),
        ("2a03", "8036", True, True),
        ("2341", "0036", False, True),
        ("1b4f", "9206", False, False),
    ],
    ids=["leonardo-arduino-cc", "leonardo-arduino-org", "leonardo-bootloader", "other-vendor"],
)
def test_hotplugged_device_gets_link_and_ignore_flag_by_usb_id(
    usb_host, vendor, product, linked, ignored
):
    tty = plug(vendor, product)
    assert LINK.exists() is linked
    if linked:
        assert LINK.resolve() == tty
        stat = root("stat", "-c", "%G %a", str(tty)).stdout.split()
        assert stat == ["dialout", "660"]
    assert (properties(str(tty)).get("ID_MM_DEVICE_IGNORE") == "1") is ignored


def test_unplug_removes_the_link(usb_host):
    plug("2341", "8036")
    assert LINK.exists()
    unplug()
    root("udevadm", "settle")
    assert not LINK.exists()
