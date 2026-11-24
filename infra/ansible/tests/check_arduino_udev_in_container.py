import json
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

ANSIBLE_DIR = Path(__file__).resolve().parents[1]
IMAGE = "mlc-arduino-udev-noble"
PLAYBOOK = "arduino_udev.yml"
RULES = "/etc/udev/rules.d/70-moonlight-arduino.rules"
REJECTED_RULES = "/etc/udev/rules.d/71-rejected.rules"
RECAP = re.compile(r"changed=(\d+)\s+unreachable=(\d+)\s+failed=(\d+)")


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)  # noqa: S603 - argv lists built here, no shell


def build_image() -> None:
    built = run(
        ["docker", "build", "-q", "-t", IMAGE, str(ANSIBLE_DIR / "tests" / "arduino-udev-image")]
    )
    if built.returncode:
        sys.exit(f"image build failed:\n{built.stderr}")


def start_laptop() -> str:
    name = f"mlc-role-check-{uuid.uuid4().hex[:8]}"
    started = run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "--privileged",
            "--cgroupns=host",
            "-v",
            "/sys/fs/cgroup:/sys/fs/cgroup:rw",
            "--tmpfs",
            "/run",
            "--tmpfs",
            "/run/lock",
            "-v",
            f"{ANSIBLE_DIR}:/srv/ansible:ro",
            IMAGE,
        ]
    )
    if started.returncode:
        sys.exit(f"container start failed:\n{started.stderr}")
    for _ in range(60):
        state = run(["docker", "exec", name, "systemctl", "is-system-running", "--wait"])
        if state.stdout.strip() in {"running", "degraded"}:
            return name
        time.sleep(0.5)
    run(["docker", "rm", "-f", name])
    sys.exit(f"systemd in {name} never finished booting: {state.stdout.strip()}")


def on_laptop(name: str, *cmd: str) -> subprocess.CompletedProcess:
    return run(["docker", "exec", "-w", "/srv/ansible", name, *cmd])


def play(name: str, extra_vars: dict | None = None) -> dict:
    vars_ = {"target": "localhost", **(extra_vars or {})}
    done = on_laptop(
        name,
        "ansible-playbook",
        "-i",
        "localhost,",
        "-c",
        "local",
        "-e",
        json.dumps(vars_),
        PLAYBOOK,
    )
    recap = RECAP.search(done.stdout)
    return {
        "extra_vars": vars_,
        "rc": done.returncode,
        "changed": int(recap.group(1)) if recap else None,
        "failed": int(recap.group(3)) if recap else None,
        "output": done.stdout.splitlines()[-40:],
    }


def service(name: str, query: str) -> str:
    return on_laptop(name, "systemctl", query, "ModemManager.service").stdout.strip()


def exercise(name: str) -> dict:
    modemmanager_before = service(name, "is-active")
    first = play(name)
    second = play(name)
    rule = on_laptop(name, "cat", RULES).stdout
    verify = on_laptop(name, "udevadm", "verify", RULES)
    rejected = play(
        name, {"arduino_udev_symlink": 'bad"name', "arduino_udev_rules_path": REJECTED_RULES}
    )
    return {
        "modemmanager_before": modemmanager_before,
        "first_run": first,
        "second_run": second,
        "rule": rule,
        "udevadm_verify": {
            "rc": verify.returncode,
            "stdout": verify.stdout,
            "stderr": verify.stderr,
        },
        "modemmanager_after": {
            "is_enabled": service(name, "is-enabled"),
            "is_active": service(name, "is-active"),
        },
        "malformed_rule_run": rejected,
        "malformed_rule_installed": on_laptop(name, "test", "-e", REJECTED_RULES).returncode == 0,
    }


def judge(seen: dict) -> dict[str, bool]:
    rule = seen["rule"]
    return {
        "ModemManager running before the role": seen["modemmanager_before"] == "active",
        "first run applies changes": seen["first_run"]["rc"] == 0
        and bool(seen["first_run"]["changed"]),
        "second run changes nothing": seen["second_run"]["rc"] == 0
        and seen["second_run"]["changed"] == 0,
        "installed rule passes udevadm verify": seen["udevadm_verify"]["rc"] == 0,
        "rule links the Leonardo to /dev/moonlight-arduino": 'ATTRS{idProduct}=="8036"' in rule
        and 'SYMLINK+="moonlight-arduino"' in rule,
        "rule hides Arduino from ModemManager": 'ENV{ID_MM_DEVICE_IGNORE}="1"' in rule,
        "ModemManager masked and stopped": seen["modemmanager_after"]
        == {"is_enabled": "masked", "is_active": "inactive"},
        "malformed rule rejected and not installed": seen["malformed_rule_run"]["rc"] != 0
        and not seen["malformed_rule_installed"],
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
