import json
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import check_agent_service_in_container as agent
import check_bot_release_in_container as bot
import check_firmware_flash_in_container as firmware
from check_arduino_udev_in_container import RECAP, build_image, on_laptop, run, start_laptop
from check_bot_service_in_container import EXTRA_VARS as BOT_SERVICE_VARS
from check_bot_service_in_container import play as install_bot_service

DEPLOYER = "/opt/mlc-deployer"
INVENTORY = "/etc/mlc-fresh-inventory.yml"
CHECK_TIMEOUT = "30"
NO_LOCK = "has no uv.lock"
LEFT_STOPPED = "was not running before the flash; left stopped"
INACTIVE_SYSTEMCTL = f"""#!/bin/sh
echo "$(id -un) systemctl $*" >> {firmware.CALLS}
if [ "$2" = is-active ]; then echo inactive; exit 3; fi
exit 0
"""
AGENT_HOST_VARS = {
    "ansible_host": agent.TAILSCALE_IP,
    "ansible_connection": "local",
    "ansible_python_interpreter": "/usr/bin/python3",
    "agent_service_user": agent.USER,
    "agent_service_repo": f"file://{agent.BARE}",
    "vault_mlc_agent_token": agent.TOKEN,
    "agent_service_restart_sec": 1,
}
STATE = (
    "import json, sys, urllib.request\n"
    "req = urllib.request.Request(f'http://{sys.argv[1]}:8787/state',"
    " headers={'Authorization': f'Bearer {sys.argv[2]}'})\n"
    "try:\n"
    "    print(json.load(urllib.request.urlopen(req, timeout=3)).get('status'))\n"
    "except OSError as exc:\n"
    "    print(type(exc).__name__)\n"
)


def in_laptop(case) -> dict:
    name = start_laptop()
    try:
        with tempfile.TemporaryDirectory(prefix="mlc-fresh-host-") as tmp:
            return case(name, Path(tmp))
    finally:
        run(["docker", "rm", "-f", name])


def bot_fresh(name: str) -> dict:
    return {
        "bot": bot.show(name).get("ActiveState"),
        "serial": bot.serial(name),
        "releases": sorted(on_laptop(name, "ls", "-A", bot.ROOT).stdout.split()),
        "link_exists": on_laptop(name, "test", "-e", bot.LINK).returncode == 0
        or on_laptop(name, "test", "-L", bot.LINK).returncode == 0,
    }


def bot_case(name: str, work: Path) -> dict:
    bare, shas = bot.make_repo(work)
    bot.prepare(name)
    bot.install_tools(name, bare)
    seen = {"shas": shas, "bot_service_install": install_bot_service(name, BOT_SERVICE_VARS)}
    seen["before"] = bot_fresh(name)
    seen["nolock"] = bot.play(name, "nolock")
    seen["after_nolock"] = bot_fresh(name)
    seen["check"] = bot.play(name, "v1", check=True)
    seen["after_check"] = bot_fresh(name)
    seen["first_install"] = bot.release(name, "v1", bot_running=False)
    return seen


def deployer(name: str) -> dict:
    run(["docker", "cp", shutil.which("uv"), f"{name}:/usr/local/bin/uv"])
    cloned = on_laptop(name, "git", "clone", "-q", "-b", "main", agent.BARE, DEPLOYER)
    synced = on_laptop(
        name,
        "env",
        "UV_PYTHON_DOWNLOADS=never",
        "uv",
        "sync",
        "-q",
        "--frozen",
        "--no-dev",
        "--project",
        DEPLOYER,
    )
    return {"rc": cloned.returncode or synced.returncode, "stderr": synced.stderr[-2000:]}


def write_inventory(name: str, work: Path) -> None:
    inventory = {
        "all": {
            "children": {
                "laptops": {"hosts": {"laptop1": AGENT_HOST_VARS}},
                "canary": {"hosts": {"laptop1": {}}},
            }
        }
    }
    (work / "inventory.yml").write_text(json.dumps(inventory))
    run(["docker", "cp", str(work / "inventory.yml"), f"{name}:{INVENTORY}"])


def mlc_deploy(name: str, *args: str) -> dict:
    done = on_laptop(
        name,
        "env",
        f"MLC_TOKEN={agent.TOKEN}",
        f"{DEPLOYER}/.venv/bin/mlc-deploy",
        *args,
        "--inventory",
        INVENTORY,
        "--playbook-dir",
        "/srv/ansible",
    )
    return {
        "rc": done.returncode,
        "stderr": done.stderr.splitlines()[-10:],
        "stdout": [line for line in done.stdout.splitlines() if line.startswith("mlc-deploy:")],
        "token_shown": agent.TOKEN in done.stdout + done.stderr,
    }


def agent_case(name: str, work: Path) -> dict:
    first, _ = agent.make_repo(work)
    agent.prepare(name, work)
    seen: dict = {"first_sha": first}
    seen["check"] = agent.play(name, {"agent_ref": first}, check=True)
    seen["check_changed_nothing"] = agent.nothing_installed(name)
    seen["deployer"] = deployer(name)
    write_inventory(name, work)
    seen["bot_unit"] = on_laptop(name, "test", "-e", f"/etc/systemd/user/{bot.UNIT}").returncode
    seen["deploy"] = mlc_deploy(name, "agent", first, "--check-timeout", CHECK_TIMEOUT)
    seen["after_deploy"] = agent.snapshot(name)
    seen["state_status"] = on_laptop(
        name, "python3", "-I", "-c", STATE, agent.TAILSCALE_IP, agent.TOKEN
    ).stdout.strip()
    return seen


def flash_check(name: str) -> dict:
    calls_before = len(firmware.lines(name, firmware.CALLS))
    done = on_laptop(
        name,
        "ansible-playbook",
        "-i",
        "localhost,",
        "-c",
        "local",
        "--check",
        "-e",
        json.dumps({**firmware.EXTRA_VARS, "firmware_hex": firmware.HEX}),
        firmware.PLAYBOOK,
    )
    recap = RECAP.search(done.stdout)
    return {
        "rc": done.returncode,
        "failed": int(recap.group(3)) if recap else None,
        "output": done.stdout.splitlines()[-20:],
        "calls": firmware.lines(name, firmware.CALLS)[calls_before:],
        "installed": on_laptop(name, "test", "-e", firmware.INSTALLED).returncode == 0,
        "script": on_laptop(name, "test", "-e", firmware.SCRIPT).returncode == 0,
    }


def firmware_case(name: str, work: Path) -> dict:
    firmware.prepare(name, work)
    (work / "stub-systemctl").write_text(INACTIVE_SYSTEMCTL)
    run(["docker", "cp", str(work / "stub-systemctl"), f"{name}:/usr/local/bin/stub-systemctl"])
    on_laptop(name, "chmod", "0755", "/usr/local/bin/stub-systemctl")
    seen = {"check": flash_check(name)}
    flashed = firmware.flash(name, "ok", {"firmware_hex": firmware.HEX})
    flashed["output"] = flashed["output"].splitlines()[-20:]
    seen["flash"] = flashed
    return seen


CASES = {"bot": bot_case, "agent": agent_case, "firmware": firmware_case}
UNTOUCHED = {"bot": "inactive", "serial": [], "releases": [], "link_exists": False}


def outcome(future) -> dict:
    try:
        return future.result()
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - the helpers sys.exit on a docker failure; one broken laptop must not hide the others' results
        return {"error": f"{type(exc).__name__}: {exc}"}


def exercise(cases: dict = CASES) -> dict:
    with ThreadPoolExecutor(len(cases)) as pool:
        futures = {key: pool.submit(in_laptop, case) for key, case in cases.items()}
        return {key: outcome(future) for key, future in futures.items()}


def verbs(calls: list[str]) -> list[str]:
    return [c.split()[3] for c in calls if " systemctl " in c and len(c.split()) > 3]


def bot_installed(b: dict) -> bool:
    installed = b["first_install"]
    return (
        installed["run"]["rc"] == 0
        and installed["link"] == f"{bot.ROOT}/{b['shas'][0]}"
        and installed["previous"] == ""
        and installed["bot"] == "inactive"
        and installed["new_serial"] == []
    )


def agent_deployed(a: dict) -> bool:
    deployed = a["after_deploy"]
    return (
        deployed["current"] == f"{agent.RELEASES}/{a['first_sha']}"
        and deployed["previous"] == ""
        and deployed["health_tailscale"] == "200"
    )


def flashed_left_stopped(flash: dict) -> bool:
    return (
        flash["rc"] == 0
        and flash["serial"] == ["X -> OK", "P -> PONG"]
        and "start" not in verbs(flash["calls"])
        and any(LEFT_STOPPED in line for line in flash["output"])
    )


RULES = {
    "bot: fresh host has the unit but no release and the bot inactive": (
        "bot",
        lambda b: b["bot_service_install"]["rc"] == 0 and b["before"] == UNTOUCHED,
    ),
    "bot: a first install of a ref without uv.lock is refused before any change": (
        "bot",
        lambda b: (
            b["nolock"]["rc"] != 0
            and any(NO_LOCK in line for line in b["nolock"]["failed"])
            and b["after_nolock"] == UNTOUCHED
        ),
    ),
    "bot: a --check first install passes and changes nothing": (
        "bot",
        lambda b: b["check"]["rc"] == 0 and b["after_check"] == UNTOUCHED,
    ),
    "bot: a first install with the bot inactive links the release and leaves it stopped": (
        "bot",
        bot_installed,
    ),
    "agent: a --check first install passes and installs nothing": (
        "agent",
        lambda a: a["check"]["rc"] == 0 and a["check_changed_nothing"] is True,
    ),
    "agent: the deployer venv was built from this commit": (
        "agent",
        lambda a: a["deployer"]["rc"] == 0,
    ),
    "agent: mlc-deploy first install with no bot passes its check": (
        "agent",
        lambda a: (
            a["bot_unit"] != 0
            and a["deploy"]["rc"] == 0
            and any("laptop1 passed /health and /state" in line for line in a["deploy"]["stdout"])
            and a["state_status"] == "no_bot"
        ),
    ),
    "agent: the first install is the deployed sha with no previous": ("agent", agent_deployed),
    "agent: the token never reaches mlc-deploy output": (
        "agent",
        lambda a: a["deploy"]["token_shown"] is False,
    ),
    "firmware: a --check flash passes and touches nothing": (
        "firmware",
        lambda f: (
            f["check"]["rc"] == 0
            and f["check"]["calls"] == []
            and f["check"]["installed"] is False
            and f["check"]["script"] is False
        ),
    ),
    "firmware: a flash with the bot inactive verifies and leaves it stopped": (
        "firmware",
        lambda f: flashed_left_stopped(f["flash"]),
    ),
}


def holds(family: str, rule, seen: dict) -> bool:
    try:
        return bool(rule(seen[family]))
    except (KeyError, TypeError, IndexError, AttributeError):
        return False


def judge(seen: dict) -> dict[str, bool]:
    return {name: holds(family, rule, seen) for name, (family, rule) in RULES.items()}


def main() -> None:
    build_image()
    seen = exercise()
    checks = judge(seen)
    for check, ok in checks.items():
        print(f"{'PASS' if ok else 'FAIL'}  {check}", file=sys.stderr)
    print(json.dumps({"checks": checks, **seen}, indent=2))
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
