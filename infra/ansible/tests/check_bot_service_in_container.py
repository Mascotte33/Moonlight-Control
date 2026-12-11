import json
import sys
import time
from pathlib import Path

from check_arduino_udev_in_container import RECAP, build_image, on_laptop, run, start_laptop

REPO = Path(__file__).resolve().parents[3]
PLAYBOOK = "bot_service.yml"
USER = "bot"
FW = "/var/lib/mlc-fw"
MODE = f"{FW}/mode"
UNIT = "moonlight-bot.service"
RELEASE_ID = "moonlight-release-inputs"
FAKE_BOT = "/srv/ansible/tests/bot_service_fake_bot.py"
EXTRA_VARS = {
    "target": "localhost",
    "bot_service_user": USER,
    "bot_service_exec_start": f"/usr/bin/python3 -I {FAKE_BOT} {MODE}",
    "bot_service_release_port": f"{FW}/moonlight-arduino",
    "bot_service_watchdog_sec": 2,
    "bot_service_restart_sec": 1,
    "bot_service_start_limit_interval_sec": 60,
    "bot_service_start_limit_burst": 3,
    "bot_service_timeout_stop_sec": 5,
}


def wait_for(check, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.2)
    return False


def prepare(name: str) -> None:
    on_laptop(name, "useradd", "-m", USER)
    on_laptop(name, "install", "-d", "-o", USER, "-g", USER, FW, "/opt/sim")
    for module in ("fake_arduino.py", "leonardo_bootloader.py"):
        run(["docker", "cp", str(REPO / "src" / "mlc" / "sim" / module), f"{name}:/opt/sim/"])
    on_laptop(name, "loginctl", "enable-linger", USER)
    uid = on_laptop(name, "id", "-u", USER).stdout.strip()
    if not wait_for(
        lambda: on_laptop(name, "test", "-S", f"/run/user/{uid}/systemd/private").returncode == 0
    ):
        sys.exit("the bot user's systemd manager never started")
    run(
        [
            "docker",
            "exec",
            "-d",
            "-u",
            USER,
            name,
            "python3",
            "-I",
            "/srv/ansible/tests/bot_service_serial_recorder.py",
            FW,
            "/opt/sim",
        ]
    )
    if not wait_for(lambda: on_laptop(name, "test", "-e", f"{FW}/serial.log").returncode == 0):
        sys.exit("the firmware emulator never started")


def play(name: str, extra_vars: dict) -> dict:
    done = on_laptop(
        name,
        "ansible-playbook",
        "-i",
        "localhost,",
        "-c",
        "local",
        "-e",
        json.dumps(extra_vars),
        PLAYBOOK,
    )
    recap = RECAP.search(done.stdout)
    return {
        "rc": done.returncode,
        "changed": int(recap.group(1)) if recap else None,
        "output": done.stdout.splitlines()[-30:],
    }


def user_systemctl(name: str, *args: str):
    runtime = f"XDG_RUNTIME_DIR=/run/user/{on_laptop(name, 'id', '-u', USER).stdout.strip()}"
    return on_laptop(
        name, "runuser", f"--user={USER}", "--", "env", runtime, "systemctl", "--user", *args
    )


def show(name: str) -> dict:
    out = user_systemctl(
        name, "show", UNIT, "-p", "ActiveState,SubState,Result,NRestarts,UnitFileState"
    ).stdout
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def serial(name: str) -> list[str]:
    return on_laptop(name, "cat", f"{FW}/serial.log").stdout.splitlines()


def set_mode(name: str, mode: str) -> None:
    on_laptop(name, "runuser", "-u", USER, "--", "sh", "-c", f"echo {mode} > {MODE}")


def releases_after(name: str, before: int, expected: int) -> int:
    wait_for(lambda: len(serial(name)) >= before + expected)
    time.sleep(0.5)
    return len(serial(name)) - before


def journald(name: str, signal: str) -> None:
    on_laptop(name, "pkill", f"-{signal}", "-x", "systemd-journal")


def scenario_stop(name: str, journal_busy: bool = False) -> dict:
    set_mode(name, "run")
    before = len(serial(name))
    user_systemctl(name, "start", UNIT)
    active = wait_for(lambda: show(name).get("ActiveState") == "active")
    time.sleep(3)
    survived_watchdog = show(name)
    if journal_busy:
        journald(name, "STOP")
    try:
        user_systemctl(name, "stop", UNIT)
        inactive = wait_for(lambda: show(name).get("ActiveState") == "inactive")
        if journal_busy:
            time.sleep(1)
    finally:
        if journal_busy:
            journald(name, "CONT")
    return {
        "active": active,
        "pinging_bot_outlives_watchdog": survived_watchdog,
        "inactive_after_stop": inactive,
        "releases": releases_after(name, before, 1),
    }


def scenario_restart(name: str, mode: str) -> dict:
    set_mode(name, mode)
    before = len(serial(name))
    user_systemctl(name, "start", UNIT)
    baseline = int(show(name).get("NRestarts", "0"))
    restarted = wait_for(
        lambda: (
            int(show(name).get("NRestarts", "0")) > baseline
            and show(name).get("ActiveState") == "active"
        )
    )
    after_restart = show(name)
    releases = releases_after(name, before, 1)
    user_systemctl(name, "stop", UNIT)
    wait_for(lambda: show(name).get("ActiveState") == "inactive")
    return {
        "restarted": restarted,
        "after_restart": after_restart,
        "releases_before_stop": releases,
        "releases_total": releases_after(name, before, releases + 1),
    }


def scenario_crashloop(name: str) -> dict:
    set_mode(name, "crashloop")
    before = len(serial(name))
    user_systemctl(name, "start", UNIT)
    gave_up = wait_for(lambda: show(name).get("ActiveState") == "failed", timeout=30)
    final = show(name)
    starts = EXTRA_VARS["bot_service_start_limit_burst"]
    return {
        "gave_up": gave_up,
        "final": final,
        "starts": starts,
        "releases": releases_after(name, before, starts),
    }


def exercise(name: str) -> dict:
    prepare(name)
    first = play(name, EXTRA_VARS)
    second = play(name, EXTRA_VARS)
    refused = play(name, {**EXTRA_VARS, "bot_service_exec_start": "/opt/bot --live-mode"})
    untouched = show(name)
    seen = {
        "first_run": first,
        "second_run": second,
        "live_exec_start_run": refused,
        "after_install": untouched,
        "unit": on_laptop(name, "cat", f"/etc/systemd/user/{UNIT}").stdout,
        "serial_after_install": serial(name),
        "stop": scenario_stop(name),
        "busy_journal_stop": scenario_stop(name, journal_busy=True),
        "crash": scenario_restart(name, "crash"),
        "watchdog": scenario_restart(name, "hang"),
        "crashloop": scenario_crashloop(name),
    }
    seen["serial"] = serial(name)
    seen["journal"] = on_laptop(
        name,
        "journalctl",
        "--no-pager",
        "-o",
        "cat",
        f"_SYSTEMD_USER_UNIT={UNIT}",
        "+",
        f"USER_UNIT={UNIT}",
    ).stdout.splitlines()[-80:]
    seen["release_journal"] = on_laptop(
        name,
        "journalctl",
        "--no-pager",
        "-o",
        "cat",
        f"SYSLOG_IDENTIFIER={RELEASE_ID}",
        f"_UID={on_laptop(name, 'id', '-u', USER).stdout.strip()}",
    ).stdout.splitlines()
    return seen


def judge(seen: dict) -> dict[str, bool]:
    journal = "\n".join(seen["journal"])
    crash, watchdog = seen["crash"], seen["watchdog"]
    return {
        "first run applies changes": seen["first_run"]["rc"] == 0
        and bool(seen["first_run"]["changed"]),
        "second run changes nothing": seen["second_run"]["rc"] == 0
        and seen["second_run"]["changed"] == 0,
        "ExecStart touching live mode is refused": seen["live_exec_start_run"]["rc"] != 0,
        "nothing starts the bot after install": seen["after_install"].get("ActiveState")
        == "inactive"
        and seen["after_install"].get("UnitFileState") == "static"
        and seen["serial_after_install"] == [],
        "pinging bot survives the watchdog": seen["stop"]["pinging_bot_outlives_watchdog"].get(
            "NRestarts"
        )
        == "0"
        and seen["stop"]["pinging_bot_outlives_watchdog"].get("ActiveState") == "active",
        "stop releases all inputs": seen["stop"]["inactive_after_stop"]
        and seen["stop"]["releases"] == 1,
        "stop while journald is busy releases all inputs": seen["busy_journal_stop"][
            "inactive_after_stop"
        ]
        and seen["busy_journal_stop"]["releases"] == 1,
        "crash releases, then restarts": crash["restarted"] and crash["releases_before_stop"] == 1,
        "watchdog timeout releases, then restarts": watchdog["restarted"]
        and watchdog["releases_before_stop"] == 1
        and "Watchdog timeout" in journal,
        "stop after a restart releases again": crash["releases_total"] == 2
        and watchdog["releases_total"] == 2,
        "crash loop hits the start limit, releasing each time": seen["crashloop"]["gave_up"]
        and seen["crashloop"]["starts"] == 3
        and seen["crashloop"]["releases"] == seen["crashloop"]["starts"]
        and "Start request repeated too quickly" in journal,
        "only X ever reaches the firmware": bool(seen["serial"]) and set(seen["serial"]) == {"X"},
        "release script logs each release": sum(
            "released all inputs" in line for line in seen["release_journal"]
        )
        == len(seen["serial"]),
    }


def main() -> None:
    build_image()
    name = start_laptop()
    try:
        seen = exercise(name)
    finally:
        run(["docker", "rm", "-f", name])
    checks = judge(seen)
    for check, ok in checks.items():
        print(f"{'PASS' if ok else 'FAIL'}  {check}", file=sys.stderr)
    print(json.dumps({"checks": checks, **seen}, indent=2))
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
