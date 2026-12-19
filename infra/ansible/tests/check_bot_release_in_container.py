import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from check_arduino_udev_in_container import RECAP, build_image, on_laptop, run, start_laptop
from check_bot_service_in_container import (
    EXTRA_VARS,
    USER,
    prepare,
    serial,
    set_mode,
    show,
    user_systemctl,
    wait_for,
)
from check_bot_service_in_container import play as install_bot_service

HOME = f"/home/{USER}"
ROOT = f"{HOME}/moonlight-releases"
LINK = f"{HOME}/Moonlight"
BARE = "/opt/moonlight.git"
PWNED = f"{HOME}/pwned"
UNIT = "moonlight-bot.service"
BUILD_TASK = "Check out the release and sync its environment"
PYPROJECT = """[project]
name = "moonlight-fake"
version = "{version}"
requires-python = ">=3.12"
dependencies = []
"""
NOLOCK_PYPROJECT = """[build-system]
requires = ["setuptools>=61.0", "wheel"]
build-backend = "setuptools.build_meta"

[project]
name = "moonlight-fake"
version = "0"
requires-python = ">=3.12"
dependencies = []
"""


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["git", "-c", "user.name=mlc", "-c", "user.email=mlc@localhost", *args],  # noqa: S607 - git on PATH
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def make_repo(work: Path) -> tuple[Path, list[str]]:
    src = work / "src"
    src.mkdir()
    git(src, "init", "-q", "-b", "main")
    shas = []
    for version in ("1", "2", "3", "4"):
        (src / "pyproject.toml").write_text(PYPROJECT.format(version=version))
        subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["uv", "lock", "--quiet", "--offline"],  # noqa: S607 - uv on PATH
            cwd=src,
            check=True,
        )
        git(src, "add", "pyproject.toml", "uv.lock")
        git(src, "commit", "-q", "-m", f"v{version}")
        git(src, "tag", "-a", f"v{version}", "-m", f"v{version}")
        shas.append(git(src, "rev-parse", "HEAD"))
    git(src, "switch", "-q", "-c", "nolock")
    git(src, "rm", "-q", "uv.lock")
    (src / "pyproject.toml").write_text(NOLOCK_PYPROJECT)
    git(src, "commit", "-q", "-am", "moonlight layout without uv.lock")
    git(src, "tag", "-a", "nolock", "-m", "nolock")
    git(src, "switch", "-q", "main")
    git(work, "clone", "-q", "--bare", str(src), "bare.git")
    return work / "bare.git", shas


def install_tools(name: str, bare: Path) -> None:
    run(["docker", "cp", str(bare), f"{name}:{BARE}"])
    on_laptop(name, "chown", "-R", f"{USER}:{USER}", BARE)
    on_laptop(name, "install", "-d", "-o", USER, "-g", USER, f"{HOME}/.local", f"{HOME}/.local/bin")
    run(["docker", "cp", shutil.which("uv"), f"{name}:{HOME}/.local/bin/uv"])
    on_laptop(name, "chown", f"{USER}:{USER}", f"{HOME}/.local/bin/uv")


def play(name: str, ref: str, check: bool = False, **more) -> dict:
    extra = {
        "target": "localhost",
        "bot_release_user": USER,
        "bot_release_repo": BARE,
        "bot_release_ref": ref,
        **more,
    }
    done = on_laptop(
        name,
        "ansible-playbook",
        "-i",
        "localhost,",
        "-c",
        "local",
        *(["--check"] if check else []),
        "-e",
        json.dumps(extra),
        "bot_release.yml",
    )
    recap = RECAP.search(done.stdout)
    tasks = [line for line in done.stdout.splitlines() if line.startswith("TASK [")]
    return {
        "rc": done.returncode,
        "last_task": tasks[-1] if tasks else "",
        "changed": int(recap.group(1)) if recap else None,
        "output": done.stdout.splitlines()[-25:],
        "failed": [line for line in done.stdout.splitlines() if '"msg":' in line],
    }


def start_bot(name: str) -> bool:
    set_mode(name, "run")
    user_systemctl(name, "start", UNIT)
    return wait_for(lambda: show(name).get("ActiveState") == "active")


def snapshot(name: str) -> dict:
    return {
        "link": on_laptop(name, "readlink", LINK).stdout.strip(),
        "releases": sorted(on_laptop(name, "ls", "-A", ROOT).stdout.split()),
        "previous": on_laptop(name, "cat", f"{ROOT}/previous").stdout.strip(),
        "bot": show(name).get("ActiveState"),
        "serial": serial(name),
        "x_written_ns": on_laptop(
            name, "stat", "-c", "%.9Y", "/var/lib/mlc-fw/serial.log"
        ).stdout.strip(),
        "link_written_ns": on_laptop(name, "stat", "-c", "%.9Y", LINK).stdout.strip(),
        "venv_prefix": on_laptop(
            name,
            "runuser",
            "-u",
            USER,
            "--",
            f"{LINK}/.venv/bin/python",
            "-c",
            "import sys; print(sys.prefix)",
        ).stdout.strip(),
        "venv_cfg": on_laptop(name, "realpath", "-e", f"{LINK}/.venv/pyvenv.cfg").stdout.strip(),
        "link_tmp_left": on_laptop(name, "test", "-e", f"{HOME}/.Moonlight.new").returncode == 0,
    }


def release(name: str, ref: str, bot_running: bool, **more) -> dict:
    started = start_bot(name) if bot_running else None
    before = len(serial(name))
    outcome = play(name, ref, **more)
    wait_for(lambda: len(serial(name)) >= before + (1 if bot_running else 0), timeout=5)
    return {
        "bot_was_active": started,
        "run": outcome,
        "new_serial": serial(name)[before:],
        **snapshot(name),
    }


def exercise(name: str, bare: Path, shas: list[str]) -> dict:
    prepare(name)
    install_tools(name, bare)
    seen = {"bot_service_install": install_bot_service(name, EXTRA_VARS)}
    seen["bot_active_before_refused"] = start_bot(name)
    before = len(serial(name))
    seen["refused"] = {
        ref or "<empty>": play(name, ref)
        for ref in ("", "nope", f"--upload-pack=touch {PWNED}", "0" * 40)
    }
    on_laptop(name, "install", "-d", "-o", USER, "-g", USER, LINK)
    seen["refused"]["real directory"] = play(name, "v1")
    seen["real_directory_kept"] = on_laptop(name, "test", "-d", LINK).returncode == 0
    on_laptop(name, "rmdir", LINK)
    seen["check_run"] = play(name, "v1", check=True)
    seen["after_refused"] = {
        "bot": show(name).get("ActiveState"),
        "new_serial": serial(name)[before:],
        "root_exists": on_laptop(name, "test", "-e", ROOT).returncode == 0,
        "link_exists": on_laptop(name, "test", "-L", LINK).returncode == 0,
        "pwned": on_laptop(name, "test", "-e", PWNED).returncode == 0,
    }
    seen["v1"] = release(name, "v1", bot_running=True)
    seen["v1_again"] = release(name, "v1", bot_running=False)
    seen["v2"] = release(name, shas[1], bot_running=True)
    seen["nolock"] = release(name, "nolock", bot_running=True)
    user_systemctl(name, "stop", UNIT)
    seen["v3"] = release(name, "v3", bot_running=False)
    seen["v4"] = release(name, "v4", bot_running=False)
    seen["rollback"] = release(name, seen["v4"]["previous"], bot_running=True)
    seen["after_rollback"] = show(name)
    seen["flag_rollback"] = release(name, "", bot_running=True, bot_release_rollback=True)
    seen["flag_rollback_again"] = release(name, "", bot_running=True, bot_release_rollback=True)
    on_laptop(name, "sh", "-c", f"echo {shas[0]} > {ROOT}/previous")
    seen["rollback_missing_dir"] = release(name, "", bot_running=True, bot_release_rollback=True)
    on_laptop(name, "rm", f"{ROOT}/previous")
    seen["rollback_no_previous"] = release(name, "", bot_running=True, bot_release_rollback=True)
    return seen


def releases_of(shas: list[str], *indices: int) -> list[str]:
    return sorted([shas[i] for i in indices] + ["previous"])


def refused_before_change(seen: dict, shas: list[str], reason: str) -> bool:
    return (
        seen["run"]["rc"] != 0
        and any(reason in line for line in seen["run"]["failed"])
        and seen["bot_was_active"]
        and seen["bot"] == "active"
        and seen["new_serial"] == []
        and seen["link"] == f"{ROOT}/{shas[2]}"
    )


def judge(seen: dict, shas: list[str]) -> dict[str, bool]:
    v1, v1_again, v2, v3, v4, back = (
        seen[k] for k in ("v1", "v1_again", "v2", "v3", "v4", "rollback")
    )
    refused = seen["refused"]
    after = seen["after_refused"]
    flag, again = seen["flag_rollback"], seen["flag_rollback_again"]
    nolock = seen["nolock"]
    switches = [v1, v2, back]
    return {
        "bot_service is installed": seen["bot_service_install"]["rc"] == 0,
        "empty and unsafe refs fail the guard": all(
            refused[ref]["rc"] != 0 and "Refuse an empty or unsafe ref" in refused[ref]["last_task"]
            for ref in ("<empty>", f"--upload-pack=touch {PWNED}")
        ),
        "unresolvable refs fail to resolve": all(
            refused[ref]["rc"] != 0
            and "Resolve the ref to a commit sha" in refused[ref]["last_task"]
            for ref in ("nope", "0" * 40)
        ),
        "a real ~/Moonlight directory is refused": refused["real directory"]["rc"] != 0
        and "Refuse a Moonlight path that is not a symlink"
        in refused["real directory"]["last_task"]
        and seen["real_directory_kept"],
        "a refused run changes nothing": seen["bot_active_before_refused"]
        and after["bot"] == "active"
        and after["new_serial"] == []
        and not after["root_exists"]
        and not after["link_exists"]
        and not after["pwned"],
        "a --check run on a fresh host passes": seen["check_run"]["rc"] == 0,
        "a tag installs and links the release": v1["run"]["rc"] == 0
        and v1["link"] == f"{ROOT}/{shas[0]}"
        and v1["venv_prefix"] == f"{LINK}/.venv"
        and v1["venv_cfg"] == f"{ROOT}/{shas[0]}/.venv/pyvenv.cfg",
        "a full sha installs and links the release": v2["run"]["rc"] == 0
        and v2["link"] == f"{ROOT}/{shas[1]}",
        "a ref without uv.lock changes nothing": nolock["run"]["rc"] != 0
        and any("has no uv.lock" in line for line in nolock["run"]["failed"])
        and BUILD_TASK in nolock["run"]["last_task"]
        and nolock["bot_was_active"]
        and nolock["bot"] == "active"
        and nolock["new_serial"] == []
        and nolock["link"] == f"{ROOT}/{shas[1]}"
        and nolock["releases"] == v2["releases"],
        "a second run with the same ref changes nothing": v1_again["run"]["rc"] == 0
        and v1_again["run"]["changed"] == 0
        and v1_again["new_serial"] == [],
        "the switch stops a running bot and releases all inputs": all(
            s["bot_was_active"] and s["bot"] == "inactive" and s["new_serial"] == ["X"]
            for s in switches
        ),
        "inputs are released before the symlink switches": all(
            s["x_written_ns"]
            and s["link_written_ns"]
            and float(s["x_written_ns"]) <= float(s["link_written_ns"])
            for s in switches
        ),
        "the role never starts the bot": all(
            seen[k]["bot"] == "inactive" for k in ("v1", "v1_again", "v2", "v3", "v4", "rollback")
        )
        and seen["after_rollback"].get("ActiveState") == "inactive",
        "the previous sha is recorded": v1["previous"] == ""
        and v2["previous"] == shas[0]
        and v3["previous"] == shas[1]
        and v4["previous"] == shas[2],
        "only the last 3 releases are kept": v3["releases"] == releases_of(shas, 0, 1, 2)
        and v4["releases"] == releases_of(shas, 1, 2, 3),
        "rolling back to previous relinks it": back["run"]["rc"] == 0
        and back["link"] == f"{ROOT}/{shas[2]}"
        and back["previous"] == shas[3]
        and back["releases"] == releases_of(shas, 1, 2, 3),
        "no temp symlink is left behind": not any(
            s["link_tmp_left"] for s in (v1, v2, v3, v4, back)
        ),
        "rollback=true stops the bot, relinks previous and swaps previous": flag["run"]["rc"] == 0
        and flag["bot_was_active"]
        and flag["new_serial"] == ["X"]
        and float(flag["x_written_ns"]) <= float(flag["link_written_ns"])
        and flag["link"] == f"{ROOT}/{shas[3]}"
        and flag["previous"] == shas[2],
        "rollback again ends on the deployed release": again["run"]["rc"] == 0
        and again["bot_was_active"]
        and again["new_serial"] == ["X"]
        and again["link"] == f"{ROOT}/{shas[2]}"
        and again["previous"] == shas[3]
        and again["releases"] == releases_of(shas, 1, 2, 3),
        "rollback never starts the bot": flag["bot"] == "inactive" and again["bot"] == "inactive",
        "rollback to a missing release dir is refused before any change": refused_before_change(
            seen["rollback_missing_dir"], shas, f"previous release dir {ROOT}/{shas[0]} is missing"
        )
        and seen["rollback_missing_dir"]["previous"] == shas[0],
        "rollback without previous is refused before any change": refused_before_change(
            seen["rollback_no_previous"], shas, "no previous release"
        )
        and seen["rollback_no_previous"]["previous"] == "",
        "only X ever reaches the firmware": set(seen["rollback_no_previous"]["serial"]) == {"X"},
    }


def main() -> None:
    build_image()
    with tempfile.TemporaryDirectory() as tmp:
        bare, shas = make_repo(Path(tmp))
        name = start_laptop()
        try:
            seen = exercise(name, bare, shas)
        finally:
            run(["docker", "rm", "-f", name])
    checks = judge(seen, shas)
    for check, ok in checks.items():
        print(f"{'PASS' if ok else 'FAIL'}  {check}", file=sys.stderr)
    print(json.dumps({"checks": checks, "shas": shas, **seen}, indent=2))
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
