import json
import sys
import time

from check_arduino_udev_in_container import RECAP, build_image, on_laptop, run, start_laptop

PLAYBOOK = "wol.yml"
FAKE = "/srv/ansible/tests/wol_fake_ethtool.py"
STATE = "/var/lib/mlc-fake-ethtool"
UNIT = "/etc/systemd/system/mlc-wol@.service"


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
        "output": done.stdout,
    }


def fake_mode(name: str, nic: str) -> str:
    return on_laptop(name, "cat", f"{STATE}/{nic}").stdout.strip()


def unit_enabled(name: str, nic: str) -> str:
    return on_laptop(name, "systemctl", "is-enabled", f"mlc-wol@{nic}.service").stdout.strip()


def reboot(name: str) -> None:
    run(["docker", "restart", name])
    for _ in range(60):
        state = on_laptop(name, "systemctl", "is-system-running", "--wait").stdout.strip()
        if state in {"running", "degraded"}:
            return
        time.sleep(0.5)
    sys.exit(f"systemd in {name} never finished booting after restart")


def exercise(name: str) -> dict:
    seen: dict = {}
    seen["detect_run"] = play(name)
    seen["veth_run"] = play(name, {"wol_interface": "eth0"})
    seen["unit_after_skips"] = on_laptop(name, "test", "-e", UNIT).returncode == 0
    fake = {"wol_interface": "eth0", "wol_ethtool": FAKE}
    seen["first_run"] = play(name, fake)
    seen["second_run"] = play(name, fake)
    seen["mode_after_run"] = fake_mode(name, "eth0")
    seen["unit_enabled"] = unit_enabled(name, "eth0")
    seen["unit"] = on_laptop(name, "cat", UNIT).stdout
    on_laptop(name, "sh", "-c", f"echo d > {STATE}/eth0")
    reboot(name)
    seen["mode_after_reboot"] = fake_mode(name, "eth0")
    on_laptop(name, "sh", "-c", f"echo pumb > {STATE}/eth9.supports")
    seen["no_g_run"] = play(name, {"wol_interface": "eth9", "wol_ethtool": FAKE})
    seen["no_g_mode"] = fake_mode(name, "eth9")
    seen["no_g_unit_enabled"] = unit_enabled(name, "eth9")
    return seen


def judge(seen: dict) -> dict[str, bool]:
    def ok(run_: dict) -> bool:
        return run_["rc"] == 0 and run_["failed"] == 0

    return {
        "no wired NIC: run passes and reports it": ok(seen["detect_run"])
        and "no wired NIC found" in seen["detect_run"]["output"],
        "veth without WoL: run passes and reports the skip": ok(seen["veth_run"])
        and "eth0 does not support" in seen["veth_run"]["output"],
        "skipped runs install no unit": not seen["unit_after_skips"],
        "first run sets wol g": ok(seen["first_run"])
        and bool(seen["first_run"]["changed"])
        and seen["mode_after_run"] == "g",
        "second run changes nothing": ok(seen["second_run"]) and seen["second_run"]["changed"] == 0,
        "unit enabled for the NIC": seen["unit_enabled"] == "enabled"
        and f"ExecStart={FAKE} -s %i wol g" in seen["unit"],
        "wol g restored after reboot": seen["mode_after_reboot"] == "g",
        "NIC without g: run passes and reports the skip": ok(seen["no_g_run"])
        and "eth9 does not support" in seen["no_g_run"]["output"],
        "NIC without g: nothing set, no unit enabled": seen["no_g_mode"] == ""
        and seen["no_g_unit_enabled"] != "enabled",
    }


def main() -> None:
    build_image()
    name = start_laptop()
    try:
        seen = exercise(name)
    finally:
        run(["docker", "rm", "-f", name])
    checks = judge(seen)
    for check, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'}  {check}", file=sys.stderr)
    for key in ("detect_run", "veth_run", "first_run", "second_run", "no_g_run"):
        seen[key]["output"] = seen[key]["output"].splitlines()[-30:]
    print(json.dumps({"checks": checks, **seen}, indent=2))
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
