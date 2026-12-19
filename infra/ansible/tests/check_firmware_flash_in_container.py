import json
import sys
import tempfile
from pathlib import Path

from check_arduino_udev_in_container import RECAP, build_image, on_laptop, run, start_laptop
from check_bot_service_in_container import wait_for

REPO = Path(__file__).resolve().parents[3]
PLAYBOOK = "firmware_flash.yml"
USER = "bot"
FW = "/var/lib/mlc-fw"
PORT = f"{FW}/moonlight-arduino"
CALLS = f"{FW}/calls.log"
SERIAL = f"{FW}/firmware.log"
MODE = f"{FW}/avrdude-mode"
INSTALLED = "/var/lib/moonlight-firmware/moonlight.hex"
SCRIPT = "/usr/local/libexec/moonlight-firmware-flash.py"
HEX = "/opt/fw/moonlight.hex"
NOT_VERIFIED = "firmware NOT verified"
REFUSED_HEX = "is missing or not a file; nothing changed"
SYSTEMCTL = f"""#!/bin/sh
echo "$(id -un) systemctl $*" >> {CALLS}
if [ "$2" = is-active ]; then
    if grep -q " systemctl --user stop" {CALLS}; then echo inactive; else echo active; fi
fi
exit 0
"""
AVRDUDE = f"""#!/bin/sh
echo "$(id -un) avrdude $*" >> {CALLS}
[ "$(cat {MODE})" = fail ] && {{ echo "avrdude: stub failure" >&2; exit 1; }}
exit 0
"""
EXTRA_VARS = {
    "target": "localhost",
    "firmware_flash_user": USER,
    "firmware_flash_port": PORT,
    "firmware_flash_systemctl": "/usr/local/bin/stub-systemctl --user",
    "firmware_flash_avrdude": "/usr/local/bin/stub-avrdude",
    "firmware_flash_bootloader_glob": f"{FW}/ttyACM*",
    "firmware_flash_return_timeout": 5,
}


def prepare(name: str, work: Path) -> None:
    on_laptop(name, "useradd", "-m", USER)
    on_laptop(name, "install", "-d", "-o", USER, "-g", USER, FW)
    on_laptop(name, "install", "-d", "/opt/sim/mlc/sim", "/opt/fw")
    for module in (
        "__init__.py",
        "sim/__init__.py",
        "sim/fake_arduino.py",
        "sim/leonardo_bootloader.py",
    ):
        run(["docker", "cp", str(REPO / "src" / "mlc" / module), f"{name}:/opt/sim/mlc/{module}"])
    for stub, body in (("stub-systemctl", SYSTEMCTL), ("stub-avrdude", AVRDUDE)):
        (work / stub).write_text(body)
        run(["docker", "cp", str(work / stub), f"{name}:/usr/local/bin/{stub}"])
        on_laptop(name, "chmod", "0755", f"/usr/local/bin/{stub}")
    (work / "moonlight.hex").write_text(":00000001FF\n")
    run(["docker", "cp", str(work / "moonlight.hex"), f"{name}:{HEX}"])
    emulator = (
        f"cd /opt/sim && exec python3 -m mlc.sim.fake_arduino --log {SERIAL} "
        f"--bootloader {FW}/ttyACM9 > {FW}/tty"
    )
    run(["docker", "exec", "-d", "-u", USER, name, "sh", "-c", emulator])
    if not wait_for(lambda: on_laptop(name, "test", "-s", f"{FW}/tty").returncode == 0):
        sys.exit("the firmware emulator never started")
    tty = on_laptop(name, "cat", f"{FW}/tty").stdout.strip()
    on_laptop(name, "ln", "-sf", tty, PORT)
    on_laptop(name, "runuser", "-u", USER, "--", "sh", "-c", f": > {CALLS}; : > {SERIAL}")


def lines(name: str, path: str) -> list[str]:
    return on_laptop(name, "cat", path).stdout.splitlines()


def flash(name: str, avrdude: str, extra: dict) -> dict:
    on_laptop(name, "sh", "-c", f"echo {avrdude} > {MODE}")
    wait_for(lambda: on_laptop(name, "test", "-e", f"{FW}/ttyACM9").returncode != 0, 10)
    calls_before, serial_before = len(lines(name, CALLS)), len(lines(name, SERIAL))
    done = on_laptop(
        name,
        "ansible-playbook",
        "-i",
        "localhost,",
        "-c",
        "local",
        "-e",
        json.dumps({**EXTRA_VARS, **extra}),
        PLAYBOOK,
    )
    recap = RECAP.search(done.stdout)
    return {
        "rc": done.returncode,
        "failed": int(recap.group(3)) if recap else None,
        "output": done.stdout,
        "calls": lines(name, CALLS)[calls_before:],
        "serial": lines(name, SERIAL)[serial_before:],
        "installed": on_laptop(name, "test", "-e", INSTALLED).returncode == 0,
        "script": on_laptop(name, "test", "-e", SCRIPT).returncode == 0,
    }


def exercise(name: str, work: Path) -> dict:
    prepare(name, work)
    return {
        "no_hex": flash(name, "ok", {}),
        "missing_hex": flash(name, "ok", {"firmware_hex": "/opt/fw/nope.hex"}),
        "hex_is_a_dir": flash(name, "ok", {"firmware_hex": "/opt/fw"}),
        "ok": flash(name, "ok", {"firmware_hex": HEX}),
        "avrdude_fails": flash(name, "fail", {"firmware_hex": HEX}),
    }


def untouched(case: dict) -> bool:
    return (
        case["rc"] != 0
        and case["calls"] == []
        and case["serial"] == []
        and not case["installed"]
        and not case["script"]
    )


def judge(seen: dict) -> dict[str, bool]:
    ok, failed = seen["ok"], seen["avrdude_fails"]
    verbs = [c.split()[3] for c in ok["calls"] if " systemctl " in c]
    return {
        "no firmware_hex fails before any change": untouched(seen["no_hex"])
        and "pass -e firmware_hex" in seen["no_hex"]["output"],
        "a missing hex fails before any change": untouched(seen["missing_hex"])
        and REFUSED_HEX in seen["missing_hex"]["output"],
        "a hex that is a directory fails before any change": untouched(seen["hex_is_a_dir"])
        and REFUSED_HEX in seen["hex_is_a_dir"]["output"],
        "ok copies the hex and the script and passes": ok["rc"] == 0
        and ok["failed"] == 0
        and ok["installed"]
        and ok["script"],
        "the script runs as the bot user": bool(ok["calls"])
        and all(c.split()[0] == USER for c in ok["calls"]),
        "ok stops, flashes the copied hex and starts the bot": verbs
        == ["is-active", "stop", "is-active", "start"]
        and any(f"flash:w:{INSTALLED}:i" in c for c in ok["calls"]),
        "ok releases with X then gets PONG": ok["serial"] == ["X -> OK", "P -> PONG"],
        "a failed avrdude fails the play and shows firmware NOT verified": failed["rc"] != 0
        and failed["failed"] == 1
        and NOT_VERIFIED in failed["output"]
        and "avrdude exited 1" in failed["output"]
        and any(" avrdude " in c for c in failed["calls"]),
        "a failed flash never starts the bot": not any(
            " systemctl " in c and c.split()[3] == "start" for c in failed["calls"]
        ),
        "a failed flash still released inputs first": failed["serial"][:1] == ["X -> OK"],
    }


def main() -> None:
    build_image()
    name = start_laptop()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            seen = exercise(name, Path(tmp))
    finally:
        run(["docker", "rm", "-f", name])
    checks = judge(seen)
    for check, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'}  {check}", file=sys.stderr)
    for case in seen.values():
        case["output"] = case["output"].splitlines()[-20:]
    print(json.dumps({"checks": checks, **seen}, indent=2))
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
