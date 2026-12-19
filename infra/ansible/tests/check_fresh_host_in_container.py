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


def exercise() -> dict:
    cases = {"bot": bot_case, "agent": agent_case, "firmware": firmware_case}
    with ThreadPoolExecutor(len(cases)) as pool:
        futures = {key: pool.submit(in_laptop, case) for key, case in cases.items()}
        return {key: future.result() for key, future in futures.items()}


def verbs(calls: list[str]) -> list[str]:
    return [c.split()[3] for c in calls if " systemctl " in c and len(c.split()) > 3]


def judge(seen: dict) -> dict[str, bool]:
    b, a, f = seen["bot"], seen["agent"], seen["firmware"]
    shas, first = b["shas"], a["first_sha"]
    nolock, installed = b["nolock"], b["first_install"]
    untouched = {"bot": "inactive", "serial": [], "releases": [], "link_exists": False}
    after_nolock = {
        **b["after_nolock"],
        "releases": [r for r in b["after_nolock"]["releases"] if r != "previous"],
    }
    deployed = a["after_deploy"]
    flash = f["flash"]
    return {
        "bot: fresh host has the unit but no release and the bot inactive": b[
            "bot_service_install"
        ]["rc"]
        == 0
        and b["before"] == untouched,
        "bot: a first install of a ref without uv.lock is refused before any change": nolock["rc"]
        != 0
        and any(NO_LOCK in line for line in nolock["failed"])
        and after_nolock == untouched,
        "bot: a --check first install passes and changes nothing": b["check"]["rc"] == 0
        and {
            **b["after_check"],
            "releases": [r for r in b["after_check"]["releases"] if r != "previous"],
        }
        == untouched,
        "bot: a first install with the bot inactive links the release and leaves it stopped": (
            installed["run"]["rc"] == 0
            and installed["link"] == f"{bot.ROOT}/{shas[0]}"
            and installed["previous"] == ""
            and installed["bot"] == "inactive"
            and installed["new_serial"] == []
        ),
        "agent: a --check first install passes and installs nothing": a["check"]["rc"] == 0
        and a["check_changed_nothing"],
        "agent: the deployer venv was built from this commit": a["deployer"]["rc"] == 0,
        "agent: mlc-deploy first install with no bot passes its check": a["bot_unit"] != 0
        and a["deploy"]["rc"] == 0
        and any("laptop1 passed /health and /state" in line for line in a["deploy"]["stdout"])
        and a["state_status"] == "no_bot",
        "agent: the first install is the deployed sha with no previous": deployed["current"]
        == f"{agent.RELEASES}/{first}"
        and deployed["previous"] == ""
        and deployed["health_tailscale"] == "200",
        "agent: the token never reaches mlc-deploy output": not a["deploy"]["token_shown"],
        "firmware: a --check flash passes and touches nothing": f["check"]["rc"] == 0
        and f["check"]["calls"] == []
        and not f["check"]["installed"],
        "firmware: a flash with the bot inactive verifies and leaves it stopped": flash["rc"] == 0
        and flash["serial"] == ["X -> OK", "P -> PONG"]
        and "start" not in verbs(flash["calls"])
        and any(LEFT_STOPPED in line for line in flash["output"]),
    }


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
