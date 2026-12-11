import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path

from check_arduino_udev_in_container import RECAP, build_image, on_laptop, run, start_laptop
from check_bot_release_in_container import start_bot
from check_bot_service_in_container import EXTRA_VARS, FW, USER, prepare, serial, show, wait_for
from check_bot_service_in_container import play as install_bot_service

PORT = f"{FW}/moonlight-arduino"
HEX = "/opt/fw/moonlight.hex"
STUB_DIR = "/var/lib/mlc-avrdude"
AVRDUDE = "/usr/local/bin/avrdude"
FLASHED = "/var/lib/moonlight-firmware/moonlight.hex"
NOT_VERIFIED = "firmware NOT verified"
HOLDER = "sleep 61"
AVRDUDE_STUB = f"""#!/bin/sh
echo "$*" >> {STUB_DIR}/calls.log
[ -e "$6" ] && seen=present || seen=absent
echo "$seen" >> {STUB_DIR}/bootloader.log
case "$(cat {STUB_DIR}/mode)" in
  fail) echo "avrdude: stub failure" >&2; exit 1 ;;
  vanish) rm -f {PORT} ;;
esac
exit 0
"""
HEX_BODY = ":100000000C945C000C946E000C946E000C946E00CA\n:00000001FF\n"


def install_stubs(name: str, work: Path) -> None:
    (work / "avrdude").write_text(AVRDUDE_STUB)
    (work / "moonlight.hex").write_text(HEX_BODY)
    on_laptop(name, "install", "-d", STUB_DIR, "/opt/fw")
    run(["docker", "cp", str(work / "avrdude"), f"{name}:{AVRDUDE}"])
    run(["docker", "cp", str(work / "moonlight.hex"), f"{name}:{HEX}"])
    on_laptop(name, "chmod", "0755", AVRDUDE)
    on_laptop(name, "sh", "-c", f": > {STUB_DIR}/calls.log; : > {STUB_DIR}/bootloader.log")


def set_avrdude(name: str, mode: str) -> None:
    on_laptop(name, "sh", "-c", f"echo {mode} > {STUB_DIR}/mode")


def calls(name: str) -> list[str]:
    return on_laptop(name, "cat", f"{STUB_DIR}/calls.log").stdout.splitlines()


def flash(name: str, hex_path: str) -> dict:
    extra = {
        "target": "localhost",
        "firmware_hex": hex_path,
        "firmware_sha256": hashlib.sha256(HEX_BODY.encode()).hexdigest(),
        "firmware_flash_user": USER,
        "firmware_flash_port": PORT,
        "firmware_flash_avrdude": AVRDUDE,
        "firmware_flash_bootloader_glob": f"{FW}/ttyACM*",
        "firmware_flash_return_timeout": 3,
    }
    done = on_laptop(
        name,
        "ansible-playbook",
        "-i",
        "localhost,",
        "-c",
        "local",
        "-e",
        json.dumps(extra),
        "firmware_flash.yml",
    )
    recap = RECAP.search(done.stdout)
    tasks = [line for line in done.stdout.splitlines() if line.startswith("TASK [")]
    return {
        "rc": done.returncode,
        "last_task": tasks[-1] if tasks else "",
        "changed": int(recap.group(1)) if recap else None,
        "output": done.stdout,
    }


def scenario(name: str, hex_path: str, avrdude: str, holder: bool = False) -> dict:
    set_avrdude(name, avrdude)
    active = start_bot(name)
    before, calls_before = len(serial(name)), len(calls(name))
    if holder:
        run(["docker", "exec", "-d", name, "sh", "-c", f"exec 9<>{PORT}; flock 9; exec {HOLDER}"])
        wait_for(lambda: on_laptop(name, "flock", "-n", PORT, "true").returncode != 0, 5)
    outcome = flash(name, hex_path)
    if holder:
        on_laptop(name, "pkill", "-f", HOLDER)
        wait_for(lambda: on_laptop(name, "flock", "-n", PORT, "true").returncode == 0, 5)
    time.sleep(0.5)
    return {
        "bot_was_active": active,
        "run": {**outcome, "output": outcome["output"].splitlines()[-25:]},
        "not_verified": NOT_VERIFIED in outcome["output"],
        "busy": "busy (flock held)" in outcome["output"],
        "hex_refused": "is missing or empty; nothing changed" in outcome["output"],
        "new_serial": serial(name)[before:],
        "avrdude_calls": calls(name)[calls_before:],
        "bootloader_seen": on_laptop(name, "cat", f"{STUB_DIR}/bootloader.log").stdout.split(),
        "bot_after": show(name).get("ActiveState"),
        "hex_installed": on_laptop(name, "test", "-f", FLASHED).returncode == 0,
    }


def exercise(name: str, work: Path) -> dict:
    prepare(name)
    install_stubs(name, work)
    seen = {"bot_service_install": install_bot_service(name, EXTRA_VARS)}
    seen["missing_hex"] = scenario(name, "/opt/fw/nope.hex", "ok")
    seen["busy"] = scenario(name, HEX, "ok", holder=True)
    seen["ok"] = scenario(name, HEX, "ok")
    seen["avrdude_fails"] = scenario(name, HEX, "fail")
    seen["port_never_returns"] = scenario(name, HEX, "vanish")
    return seen


def judge(seen: dict) -> dict[str, bool]:
    missing, busy, ok, failed, vanished = (
        seen[k] for k in ("missing_hex", "busy", "ok", "avrdude_fails", "port_never_returns")
    )
    after_flash = (ok, failed, vanished)
    return {
        "bot_service is installed": seen["bot_service_install"]["rc"] == 0,
        "a missing hex is refused before any change": missing["run"]["rc"] != 0
        and missing["hex_refused"]
        and missing["bot_was_active"]
        and missing["bot_after"] == "active"
        and missing["new_serial"] == []
        and missing["avrdude_calls"] == []
        and not missing["hex_installed"],
        "a busy port is refused before X or avrdude": busy["run"]["rc"] != 0
        and busy["busy"]
        and busy["new_serial"] == []
        and busy["avrdude_calls"] == [],
        "ok stops the bot, releases twice, flashes and gets PONG": ok["run"]["rc"] == 0
        and ok["bot_was_active"]
        and ok["new_serial"] == ["X", "X", "P"],
        "avrdude runs atmega32u4 avr109 on the bootloader port": ok["avrdude_calls"]
        == [f"-p atmega32u4 -c avr109 -P {FW}/ttyACM9 -b 57600 -D -U flash:w:{FLASHED}:i"]
        and ok["bootloader_seen"][-1:] == ["present"],
        "the pinned hex is the one flashed": ok["hex_installed"],
        "a failed avrdude is not verified": failed["run"]["rc"] != 0
        and failed["not_verified"]
        and failed["new_serial"] == ["X", "X"],
        "a port that never returns is not verified": vanished["run"]["rc"] != 0
        and vanished["not_verified"]
        and vanished["new_serial"] == ["X", "X"],
        "the role never starts the bot": all(s["bot_after"] != "active" for s in after_flash)
        and busy["bot_after"] != "active",
        "only X and P ever reach the firmware": all(
            set(s["new_serial"]) <= {"X", "P"} for s in (missing, busy, *after_flash)
        ),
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
    for check, ok in checks.items():
        print(f"{'PASS' if ok else 'FAIL'}  {check}", file=sys.stderr)
    print(json.dumps({"checks": checks, **seen}, indent=2))
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
