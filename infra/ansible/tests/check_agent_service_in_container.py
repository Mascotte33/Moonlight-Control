import json
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from check_arduino_udev_in_container import RECAP, build_image, on_laptop, run, start_laptop

REPO = Path(__file__).resolve().parents[3]
PLAYBOOK = "agent_service.yml"
USER = "bot"
UNIT = "mlc-agent.service"
TAILSCALE_IP = "100.100.7.7"
TAILSCALE_IP_FILE = "/etc/fake-tailscale-ip"
BARE = "/srv/mlc.git"
TOKEN = secrets.token_hex(24)
ANY_ADDRESS = ".".join("0000")
RELEASES = f"/home/{USER}/mlc-releases"
ENV_FILE = "/etc/moonlight-control/mlc-agent.env"
BASE_VARS = {
    "target": "localhost",
    "agent_service_user": USER,
    "agent_service_repo": f"file://{BARE}",
    "vault_mlc_agent_token": TOKEN,
    "agent_service_restart_sec": 1,
}
HEALTH = (
    "import sys, urllib.request\n"
    "try:\n"
    "    print(urllib.request.urlopen(f'http://{sys.argv[1]}:8787/health', timeout=3).status)\n"
    "except OSError as exc:\n"
    "    print(type(exc).__name__)\n"
)


def wait_for(check, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.3)
    return False


def git(*args: str) -> str:
    done = run(["git", *args])
    if done.returncode:
        sys.exit(f"git {' '.join(args)} failed:\n{done.stderr}")
    return done.stdout.strip()


def make_repo(workdir: Path) -> tuple[str, str]:
    bare = workdir / "mlc.git"
    git("init", "-q", "--bare", str(bare))
    git("-C", str(bare), "config", "receive.shallowUpdate", "true")
    git("-C", str(REPO), "push", "-q", str(bare), "HEAD:refs/heads/main")
    first = git("-C", str(bare), "rev-parse", "refs/heads/main")
    second = git(
        "-C",
        str(bare),
        "-c",
        "user.name=mlc-verify",
        "-c",
        "user.email=mlc-verify@localhost",
        "commit-tree",
        f"{first}^{{tree}}",
        "-p",
        first,
        "-m",
        "next release",
    )
    git("-C", str(bare), "update-ref", "refs/heads/next", second)
    return first, second


def prepare(name: str, workdir: Path) -> None:
    on_laptop(name, "useradd", "-m", USER)
    installed = on_laptop(
        name,
        "sh",
        "-c",
        "apt-get -qq update && apt-get -qq install -y --no-install-recommends iproute2 python3-apt",
    )
    if installed.returncode:
        sys.exit(f"prepare install failed:\n{installed.stderr}")
    on_laptop(name, "ip", "addr", "add", f"{TAILSCALE_IP}/32", "dev", "lo")
    set_tailscale_ip(name, TAILSCALE_IP)
    on_laptop(
        name,
        "sh",
        "-c",
        f"printf '#!/bin/sh\\ncat {TAILSCALE_IP_FILE}\\n' > /usr/local/bin/tailscale"
        " && chmod 755 /usr/local/bin/tailscale",
    )
    copied = run(["docker", "cp", str(workdir / "mlc.git"), f"{name}:{BARE}"])
    if copied.returncode:
        sys.exit(f"repo copy failed:\n{copied.stderr}")
    on_laptop(name, "chown", "-R", "root:root", BARE)


def set_tailscale_ip(name: str, value: str) -> None:
    on_laptop(name, "sh", "-c", f"printf '%s\\n' '{value}' > {TAILSCALE_IP_FILE}")


def play(name: str, extra_vars: dict, check: bool = False) -> dict:
    done = on_laptop(
        name,
        "ansible-playbook",
        "-i",
        "localhost,",
        "-c",
        "local",
        *(["--check"] if check else []),
        "-e",
        json.dumps({**BASE_VARS, **extra_vars}),
        PLAYBOOK,
    )
    recap = RECAP.search(done.stdout)
    return {
        "rc": done.returncode,
        "changed": int(recap.group(1)) if recap else None,
        "token_shown": TOKEN in done.stdout + done.stderr,
        "output": done.stdout.splitlines()[-25:],
    }


def user_systemctl(name: str, *args: str) -> subprocess.CompletedProcess:
    runtime = f"XDG_RUNTIME_DIR=/run/user/{on_laptop(name, 'id', '-u', USER).stdout.strip()}"
    return on_laptop(
        name, "runuser", f"--user={USER}", "--", "env", runtime, "systemctl", "--user", *args
    )


def show(name: str) -> dict:
    out = user_systemctl(
        name, "show", UNIT, "-p", "ActiveState,SubState,MainPID,NRestarts,UnitFileState"
    ).stdout
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def link(name: str, which: str) -> str:
    return on_laptop(name, "readlink", f"{RELEASES}/{which}").stdout.strip()


def health(name: str, host: str) -> str:
    return on_laptop(name, "python3", "-I", "-c", HEALTH, host).stdout.strip()


def snapshot(name: str) -> dict:
    return {
        "current": link(name, "current"),
        "previous": link(name, "previous"),
        "unit": show(name),
        "health_tailscale": health(name, TAILSCALE_IP),
        "health_loopback": health(name, "127.0.0.1"),
        "agent_cwd": on_laptop(
            name, "readlink", f"/proc/{show(name).get('MainPID', '0')}/cwd"
        ).stdout.strip(),
    }


def wait_healthy(name: str) -> None:
    wait_for(lambda: health(name, TAILSCALE_IP) == "200")


def nothing_installed(name: str) -> bool:
    return (
        on_laptop(name, "test", "-e", f"/etc/systemd/user/{UNIT}").returncode != 0
        and on_laptop(name, "test", "-e", RELEASES).returncode != 0
        and on_laptop(name, "test", "-e", ENV_FILE).returncode != 0
    )


def refusals(name: str, first: str) -> dict:
    seen = {
        "bind_any": play(name, {"agent_ref": first, "agent_service_bind": ANY_ADDRESS}),
        "bind_empty": play(name, {"agent_ref": first, "agent_service_bind": ""}),
        "ref_branch": play(name, {"agent_ref": "main"}),
        "token_short": play(name, {"agent_ref": first, "vault_mlc_agent_token": "short"}),
        "rollback_without_release": play(name, {"agent_rollback": True}),
    }
    for value, key in (("", "tailscale_empty"), (ANY_ADDRESS, "tailscale_any")):
        set_tailscale_ip(name, value)
        seen[key] = play(name, {"agent_ref": first})
    set_tailscale_ip(name, TAILSCALE_IP)
    seen["nothing_installed"] = nothing_installed(name)
    return seen


def crash(name: str) -> dict:
    before = show(name)
    on_laptop(name, "kill", "-9", before.get("MainPID", "0"))
    restarted = wait_for(
        lambda: (
            show(name).get("NRestarts", "0") != before.get("NRestarts", "0")
            and show(name).get("ActiveState") == "active"
        )
    )
    wait_healthy(name)
    return {"before": before, "restarted": restarted, "after": snapshot(name)}


def exercise(name: str, workdir: Path) -> dict:
    first, second = make_repo(workdir)
    prepare(name, workdir)
    seen: dict = {"first_sha": first, "second_sha": second, "refusals": refusals(name, first)}
    seen["check_install"] = play(name, {"agent_ref": first}, check=True)
    seen["check_changed_nothing"] = nothing_installed(name)
    seen["install"] = play(name, {"agent_ref": first})
    wait_healthy(name)
    seen["after_install"] = snapshot(name)
    seen["rerun"] = play(name, {"agent_ref": first})
    seen["after_rerun"] = snapshot(name)
    seen["unit_text"] = on_laptop(name, "cat", f"/etc/systemd/user/{UNIT}").stdout
    seen["env_stat"] = on_laptop(name, "stat", "-c", "%a %U %G", ENV_FILE).stdout.strip()
    seen["env_bind"] = on_laptop(name, "grep", "^MLC_BIND=", ENV_FILE).stdout.strip()
    seen["env_has_token"] = (
        on_laptop(name, "grep", "-qx", f"MLC_TOKEN={TOKEN}", ENV_FILE).returncode == 0
    )
    seen["release_owner"] = on_laptop(
        name, "stat", "-c", "%U", f"{RELEASES}/{first}/src"
    ).stdout.strip()
    seen["enabled"] = user_systemctl(name, "is-enabled", UNIT).stdout.strip()
    seen["upgrade"] = play(name, {"agent_ref": second})
    wait_healthy(name)
    seen["after_upgrade"] = snapshot(name)
    seen["rollback"] = play(name, {"agent_rollback": True})
    wait_healthy(name)
    seen["after_rollback"] = snapshot(name)
    seen["crash"] = crash(name)
    seen["journal"] = on_laptop(
        name, "journalctl", "--no-pager", "-o", "cat", f"USER_UNIT={UNIT}"
    ).stdout.splitlines()[-40:]
    return seen


def refused(run_seen: dict) -> bool:
    return run_seen["rc"] != 0 and not run_seen["token_shown"]


def judge(seen: dict) -> dict[str, bool]:
    first, second = seen["first_sha"], seen["second_sha"]
    first_dir, second_dir = f"{RELEASES}/{first}", f"{RELEASES}/{second}"
    refusals = seen["refusals"]
    install, upgraded, rolled = seen["after_install"], seen["after_upgrade"], seen["after_rollback"]
    plays = [seen[k] for k in ("install", "rerun", "upgrade", "rollback")] + list(
        v for v in refusals.values() if isinstance(v, dict)
    )
    return {
        "any-address bind is refused": refused(refusals["bind_any"]),
        "empty bind is refused": refused(refusals["bind_empty"]),
        "empty tailscale ip is refused": refused(refusals["tailscale_empty"]),
        "tailscale any-address answer is refused": refused(refusals["tailscale_any"]),
        "a branch name instead of a sha is refused": refused(refusals["ref_branch"]),
        "a short token is refused": refused(refusals["token_short"]),
        "rollback with nothing installed is refused": refused(refusals["rollback_without_release"]),
        "refused runs change nothing": refusals["nothing_installed"],
        "a --check run on a fresh host passes and installs nothing": seen["check_install"]["rc"]
        == 0
        and seen["check_changed_nothing"],
        "first run installs and starts the pinned release": seen["install"]["rc"] == 0
        and bool(seen["install"]["changed"])
        and install["current"] == first_dir
        and install["agent_cwd"] == first_dir
        and install["unit"].get("ActiveState") == "active",
        "agent answers on the Tailscale IP only": install["health_tailscale"] == "200"
        and install["health_loopback"] != "200",
        "second run reports changed=0": seen["rerun"]["rc"] == 0
        and seen["rerun"]["changed"] == 0
        and seen["after_rerun"]["unit"].get("MainPID") == install["unit"].get("MainPID"),
        "unit restarts on failure and starts at boot": "Restart=on-failure" in seen["unit_text"]
        and f"EnvironmentFile={ENV_FILE}" in seen["unit_text"]
        and seen["enabled"] == "enabled",
        "token lives only in the 0600 env file": seen["env_stat"] == f"600 {USER} {USER}"
        and seen["env_has_token"]
        and TOKEN not in seen["unit_text"]
        and seen["env_bind"] == f"MLC_BIND={TAILSCALE_IP}",
        "token never reaches the play output": not any(p["token_shown"] for p in plays),
        "release is root-owned": seen["release_owner"] == "root",
        "new ref switches current and restarts": seen["upgrade"]["rc"] == 0
        and upgraded["current"] == second_dir
        and upgraded["previous"] == first_dir
        and upgraded["agent_cwd"] == second_dir
        and upgraded["unit"].get("MainPID") != install["unit"].get("MainPID")
        and upgraded["health_tailscale"] == "200",
        "rollback returns to the previous sha and restarts": seen["rollback"]["rc"] == 0
        and rolled["current"] == first_dir
        and rolled["previous"] == second_dir
        and rolled["agent_cwd"] == first_dir
        and rolled["unit"].get("MainPID") != upgraded["unit"].get("MainPID")
        and rolled["health_tailscale"] == "200",
        "a crashed agent is restarted": seen["crash"]["restarted"]
        and seen["crash"]["after"]["health_tailscale"] == "200",
    }


def main() -> None:
    build_image()
    name = start_laptop()
    try:
        with tempfile.TemporaryDirectory(prefix="mlc-agent-service-") as workdir:
            seen = exercise(name, Path(workdir))
    finally:
        run(["docker", "rm", "-f", name])
    checks = judge(seen)
    for check, ok in checks.items():
        print(f"{'PASS' if ok else 'FAIL'}  {check}", file=sys.stderr)
    print(json.dumps({"checks": checks, **seen}, indent=2))
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
