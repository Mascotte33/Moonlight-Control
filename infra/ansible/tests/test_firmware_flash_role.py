import fcntl
import hashlib
import importlib.util
import json
import os
import pty
import select
import shutil
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

ANSIBLE = Path(__file__).resolve().parents[1]
ROLE = ANSIBLE / "roles" / "firmware_flash"
SCRIPT = ROLE / "files" / "moonlight-firmware-flash.py"
BIN = Path(sys.executable).parent
GUARD = "Refuse a run without a firmware hex"
READ_HEX = "Read the firmware hex on the PC"
MISSING_HEX = "Refuse a missing firmware hex"
NO_SHA = "Refuse a run without a pinned sha256"
MISMATCH = "Refuse a hex that does not match the pinned sha256"
MANAGER = "Read whether the bot user's systemd manager runs"
STOP = "Stop the bot so its unit releases all inputs"
STOPPED = "Refuse to flash while the bot still runs"
FLASH = "Release inputs, flash through the bootloader and require PONG"
SHOW = "Show the flashed firmware"
NOT_VERIFIED = "firmware NOT verified"
HEX = ":00000001FF\n"
HEX_SHA = hashlib.sha256(HEX.encode()).hexdigest()


def load(relative: str):
    return yaml.safe_load((ROLE / relative).read_text())


def tasks() -> list[dict]:
    return load("tasks/main.yml")


def names() -> list[str]:
    return [t["name"] for t in tasks()]


def task(name: str) -> dict:
    return next(t for t in tasks() if t["name"] == name)


def flash_module(tmp_path: Path):
    copy = tmp_path / "moonlight_firmware_flash.py"
    shutil.copy(SCRIPT, copy)
    spec = importlib.util.spec_from_file_location("moonlight_firmware_flash", copy)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def play(tmp_path: Path, task_names: list[str], extra: dict, env: dict | None = None):
    playbook = tmp_path / "play.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "gather_facts": False,
                    "vars": load("vars/main.yml"),
                    "tasks": [task(n) for n in task_names],
                }
            ]
        )
    )
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            str(BIN / "ansible-playbook"),
            "-i",
            "localhost,",
            "-c",
            "local",
            str(playbook),
            "-e",
            json.dumps({**load("defaults/main.yml"), **extra}),
        ],
        cwd=ANSIBLE,
        capture_output=True,
        text=True,
        env={**os.environ, **(env or {})},
        timeout=120,
    )


def executable(path: Path, body: str) -> Path:
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class Bench:
    def __init__(self, tmp_path: Path, bootloader: bool = True):
        self.tmp = tmp_path
        self.boot = tmp_path / "dev"
        self.boot.mkdir()
        self.port = tmp_path / "moonlight-arduino"
        self.serial_log = tmp_path / "serial.log"
        self.serial_log.write_text("")
        self.events = tmp_path / "events.log"
        self.events.write_text("")
        self.mode = tmp_path / "mode"
        self.mode.write_text("ok\n")
        self.bot = tmp_path / "bot"
        self.bot.write_text("inactive\n")
        self.mute_master, mute_slave = pty.openpty()
        self.mute = os.ttyname(mute_slave)
        self._mute_slave = mute_slave
        self.wrong_master, wrong_slave = pty.openpty()
        self.wrong = os.ttyname(wrong_slave)
        self._wrong_slave = wrong_slave
        self._answering = True
        self._answerer = threading.Thread(target=self._answer_err, daemon=True)
        self._answerer.start()
        argv = [str(BIN / "mlc-fake-arduino"), "--log", str(self.serial_log)]
        if bootloader:
            argv += ["--bootloader", str(self.boot / "ttyACM9")]
        self.fake = subprocess.Popen(argv, stdout=subprocess.PIPE, text=True)  # noqa: S603
        self.pty = self.fake.stdout.readline().strip()
        self.port.symlink_to(self.pty)
        self.hex = tmp_path / "moonlight.hex"
        self.hex.write_text(HEX)
        self.script = tmp_path / "moonlight-firmware-flash"
        shutil.copy(SCRIPT, self.script)
        self.script.chmod(0o755)
        stubs = tmp_path / "bin"
        stubs.mkdir()
        self.path = f"{stubs}:{os.environ['PATH']}"
        executable(
            stubs / "runuser",
            f"""#!/bin/sh
echo "runuser $*" >> {self.events}
case "$*" in
  *" is-active "*) cat {self.bot}; exit 3 ;;
esac
exit 0
""",
        )
        self.avrdude = executable(
            stubs / "avrdude",
            f"""#!/bin/sh
echo "avrdude $*" >> {self.events}
if [ -e "$6" ]; then echo "bootloader present" >> {self.events}; fi
sed 's/^/serial-at-flash /' {self.serial_log} >> {self.events}
case "$(cat {self.mode})" in
  fail) exit 1 ;;
  vanish) rm -f {self.port} ;;
  mute) ln -sfn {self.mute} {self.port} ;;
  wrong) ln -sfn {self.wrong} {self.port} ;;
esac
exit 0
""",
        )
        self.runtime = tmp_path / "run"
        (self.runtime / "systemd").mkdir(parents=True)
        (self.runtime / "systemd" / "private").write_text("")

    def extra(self, **overrides) -> dict:
        return {
            "firmware_flash_user": "bot",
            "firmware_flash_runtime_dir": str(self.runtime),
            "firmware_flash_script": str(self.script),
            "firmware_flash_dest": str(self.hex),
            "firmware_flash_sha256": HEX_SHA,
            "firmware_flash_port": str(self.port),
            "firmware_flash_avrdude": str(self.avrdude),
            "firmware_flash_bootloader_glob": str(self.boot / "ttyACM*"),
            "firmware_flash_bootloader_timeout": 3,
            "firmware_flash_return_timeout": 3,
            **overrides,
        }

    def run(self, **overrides):
        return play(
            self.tmp,
            [MANAGER, STOP, STOPPED, FLASH, SHOW],
            self.extra(**overrides),
            {"PATH": self.path},
        )

    def lines(self, path: Path) -> list[str]:
        return path.read_text().splitlines()

    def close(self):
        self.fake.kill()
        self.fake.wait()
        self._answering = False
        self._answerer.join()
        for fd in (self.mute_master, self._mute_slave, self.wrong_master, self._wrong_slave):
            os.close(fd)

    def _answer_err(self):
        while self._answering:
            if select.select([self.wrong_master], [], [], 0.05)[0]:
                if b"\n" in os.read(self.wrong_master, 1024):
                    os.write(self.wrong_master, b"ERR\r\n")


@pytest.fixture
def bench(tmp_path):
    made = Bench(tmp_path)
    yield made
    made.close()


@pytest.fixture
def bench_without_bootloader(tmp_path):
    made = Bench(tmp_path, bootloader=False)
    yield made
    made.close()


def output(done) -> str:
    return done.stdout + done.stderr


def test_ok_stops_the_bot_releases_flashes_and_requires_pong(bench):
    done = bench.run()
    assert done.returncode == 0, output(done)
    events = bench.lines(bench.events)
    assert events[0].endswith("stop moonlight-bot")
    assert events[1].endswith("is-active moonlight-bot")
    flash = events[2].split()
    assert flash[:12] == [
        "avrdude",
        "-p",
        "atmega32u4",
        "-c",
        "avr109",
        "-P",
        str(bench.boot / "ttyACM9"),
        "-b",
        "57600",
        "-D",
        "-U",
        f"flash:w:{bench.hex}:i",
    ]
    assert events[3:] == ["bootloader present", "serial-at-flash X -> OK"]
    assert bench.lines(bench.serial_log) == ["X -> OK", "P -> PONG"]
    assert "answered PONG" in output(done)


def test_busy_port_is_refused_before_x_or_flash(bench):
    holder = os.open(bench.port, os.O_RDWR | os.O_NOCTTY)
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        done = bench.run()
    finally:
        os.close(holder)
    assert done.returncode != 0
    assert "busy (flock held)" in output(done)
    assert "nothing flashed" in output(done)
    assert not any(e.startswith("avrdude") for e in bench.lines(bench.events))
    assert bench.lines(bench.serial_log) == []


def test_bot_that_does_not_stop_is_refused_before_x_or_flash(bench):
    bench.bot.write_text("active\n")
    done = bench.run()
    assert done.returncode != 0
    assert STOPPED in output(done)
    assert not any(e.startswith("avrdude") for e in bench.lines(bench.events))
    assert bench.lines(bench.serial_log) == []


def test_bot_still_deactivating_is_refused(bench):
    bench.bot.write_text("deactivating\n")
    done = bench.run()
    assert done.returncode != 0
    assert bench.lines(bench.serial_log) == []


def test_no_pong_after_the_flash_is_not_verified(bench):
    bench.mode.write_text("mute\n")
    done = bench.run()
    assert done.returncode != 0
    assert NOT_VERIFIED in output(done)
    assert "came back but answered" in output(done)
    assert bench.lines(bench.serial_log) == ["X -> OK"]


def test_port_that_answers_p_without_pong_is_not_verified(bench):
    bench.mode.write_text("wrong\n")
    done = bench.run()
    assert done.returncode != 0
    assert NOT_VERIFIED in output(done)
    assert "answered b'ERR' to P, not PONG" in output(done)


def test_port_that_never_returns_is_not_verified(bench):
    bench.mode.write_text("vanish\n")
    done = bench.run()
    assert done.returncode != 0
    assert NOT_VERIFIED in output(done)
    assert "did not come back within 3 s" in output(done)


def test_failed_avrdude_is_not_verified(bench):
    bench.mode.write_text("fail\n")
    done = bench.run()
    assert done.returncode != 0
    assert NOT_VERIFIED in output(done)
    assert "avrdude exited 1" in output(done)
    assert bench.lines(bench.serial_log) == ["X -> OK"]


def test_avrdude_that_cannot_start_is_not_verified(bench):
    done = bench.run(firmware_flash_avrdude=str(bench.tmp / "no-avrdude"))
    assert done.returncode != 0
    assert NOT_VERIFIED in output(done)
    assert "avrdude did not run" in output(done)
    assert bench.lines(bench.serial_log) == ["X -> OK"]


def test_no_bootloader_port_is_not_verified_and_avrdude_never_runs(bench_without_bootloader):
    done = bench_without_bootloader.run(firmware_flash_bootloader_timeout=1)
    assert done.returncode != 0
    assert NOT_VERIFIED in output(done)
    assert "no bootloader port within 1 s" in output(done)
    events = bench_without_bootloader.lines(bench_without_bootloader.events)
    assert not any(e.startswith("avrdude") for e in events)


def test_firmware_that_does_not_ack_x_is_refused_before_the_touch(bench):
    bench.port.unlink()
    bench.port.symlink_to(bench.mute)
    done = bench.run()
    assert done.returncode != 0
    assert "to X, not OK" in output(done)
    assert "nothing flashed" in output(done)
    assert not any(e.startswith("avrdude") for e in bench.lines(bench.events))


def test_missing_port_is_refused(bench):
    bench.port.unlink()
    done = bench.run()
    assert done.returncode != 0
    assert "is missing; nothing flashed" in output(done)
    assert not any(e.startswith("avrdude") for e in bench.lines(bench.events))


def test_the_bot_is_never_started_after_success_or_failure(bench):
    for mode in ("ok", "vanish"):
        bench.mode.write_text(f"{mode}\n")
        bench.run()
    for event in bench.lines(bench.events):
        if event.startswith("runuser"):
            assert event.split()[-2] in ("stop", "is-active"), event


def hex_guard(tmp_path: Path, hex_path: str, sha: str = HEX_SHA):
    return play(
        tmp_path,
        [GUARD, NO_SHA, READ_HEX, MISSING_HEX, MISMATCH],
        {"firmware_hex": hex_path, "firmware_sha256": sha},
    )


def test_missing_hex_is_refused_on_the_pc(tmp_path):
    done = hex_guard(tmp_path, str(tmp_path / "nope.hex"))
    assert done.returncode != 0
    assert "is missing or empty; nothing changed" in output(done)


def test_empty_hex_file_is_refused(tmp_path):
    (tmp_path / "empty.hex").write_text("")
    assert hex_guard(tmp_path, str(tmp_path / "empty.hex")).returncode != 0


@pytest.mark.parametrize("value", ["", " x.hex"])
def test_no_hex_argument_is_refused(tmp_path, value):
    done = hex_guard(tmp_path, value)
    assert done.returncode != 0
    assert "pass -e firmware_hex=" in output(done)


def test_present_hex_passes_the_guard(tmp_path):
    (tmp_path / "ok.hex").write_text(HEX)
    done = hex_guard(tmp_path, str(tmp_path / "ok.hex"))
    assert done.returncode == 0, output(done)


@pytest.mark.parametrize("sha", ["", "abc", "g" * 64, HEX_SHA + "0"])
def test_no_or_malformed_sha256_is_refused(tmp_path, sha):
    (tmp_path / "ok.hex").write_text(HEX)
    done = hex_guard(tmp_path, str(tmp_path / "ok.hex"), sha)
    assert done.returncode != 0
    assert "pass -e firmware_sha256=" in output(done)


def test_hex_that_does_not_match_the_pinned_sha256_is_refused_on_the_pc(tmp_path):
    (tmp_path / "ok.hex").write_text(HEX)
    done = hex_guard(tmp_path, str(tmp_path / "ok.hex"), "0" * 64)
    assert done.returncode != 0
    assert f"has sha256 {HEX_SHA}, not the" in output(done)
    assert "nothing changed" in output(done)


def test_upper_case_pinned_sha256_matches(tmp_path):
    (tmp_path / "ok.hex").write_text(HEX)
    done = hex_guard(tmp_path, str(tmp_path / "ok.hex"), HEX_SHA.upper())
    assert done.returncode == 0, output(done)


def test_script_refuses_a_mismatched_hex_before_x_or_flash(bench):
    done = bench.run(firmware_flash_sha256="0" * 64)
    assert done.returncode != 0
    assert f"has sha256 {HEX_SHA}" in output(done)
    assert "nothing flashed" in output(done)
    assert not any(e.startswith("avrdude") for e in bench.lines(bench.events))
    assert bench.lines(bench.serial_log) == []


def test_bootloader_that_reuses_the_app_port_name_is_found(tmp_path):
    module = flash_module(tmp_path)
    app = tmp_path / "ttyACM0"
    app.write_text("")

    def reenumerate():
        time.sleep(0.2)
        app.unlink()
        time.sleep(0.2)
        app.write_text("")

    worker = threading.Thread(target=reenumerate)
    worker.start()
    found = module.find_bootloader(str(tmp_path / "ttyACM*"), {str(app)}, 2.0)
    worker.join()
    assert found == str(app)


def test_existing_ports_are_not_mistaken_for_the_bootloader(tmp_path):
    module = flash_module(tmp_path)
    (tmp_path / "ttyACM0").write_text("")
    assert (
        module.find_bootloader(str(tmp_path / "ttyACM*"), {str(tmp_path / "ttyACM0")}, 0.3) is None
    )


def test_guards_run_before_any_change_and_stop_before_flash():
    order = names()
    first_change = order.index("Create the firmware and script directories")
    for guard in (GUARD, NO_SHA, MISSING_HEX, MISMATCH, "Refuse a machine without avrdude"):
        assert order.index(guard) < first_change
    assert order.index(STOP) < order.index(STOPPED) < order.index(FLASH)
    assert order[-2:] == [FLASH, SHOW]
    assert task(STOP)["failed_when"] == "firmware_flash_stop.rc not in [0, 5]"
    for state in ("active", "activating", "deactivating", "reloading"):
        assert f"'{state}'" in task(STOPPED)["failed_when"]


def test_hex_is_read_on_the_pc_without_become():
    read = task(READ_HEX)
    assert read["delegate_to"] == "localhost"
    assert read["become"] is False
    assert load("defaults/main.yml")["firmware_flash_hex"] == "{{ firmware_hex | default('') }}"
    assert read["ansible.builtin.stat"]["checksum_algorithm"] == "sha256"
    assert (
        load("defaults/main.yml")["firmware_flash_sha256"] == "{{ firmware_sha256 | default('') }}"
    )


def test_flash_task_fails_on_any_nonzero_exit():
    flash = task(FLASH)
    assert "failed_when" not in flash
    assert "ignore_errors" not in flash
    argv = flash["ansible.builtin.command"]["argv"]
    assert argv[0] == "{{ firmware_flash_script }}"
    assert argv[argv.index("--sha256") + 1] == "{{ firmware_flash_sha256 }}"


def test_role_never_starts_or_enables_a_service():
    for entry in tasks():
        assert "ansible.builtin.systemd_service" not in entry
        assert "ansible.builtin.service" not in entry
        argv = entry.get("ansible.builtin.command", {}).get("argv", [])
        for word in ("start", "restart", "enable", "reload-or-restart"):
            assert word not in argv


def test_nothing_in_the_role_turns_live_on():
    for path in ROLE.rglob("*"):
        if path.is_file():
            assert "live" not in path.read_text().lower(), path
    assert "live" not in (ANSIBLE / "firmware_flash.yml").read_text().lower()


def test_playbook_flashes_one_machine_at_a_time_and_is_not_in_site_yml():
    guard, flash = yaml.safe_load((ANSIBLE / "firmware_flash.yml").read_text())
    assert guard["hosts"] == "localhost"
    assert flash["serial"] == 1
    assert flash["max_fail_percentage"] == 0
    assert flash["hosts"] == "{{ target | default('firmware_flash_no_target') }}"
    assert flash["roles"] == [{"role": "firmware_flash"}]
    assert "firmware_flash" not in (ANSIBLE / "site.yml").read_text()


def playbook(*args: str, timeout: int = 120):
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        [str(BIN / "ansible-playbook"), "-i", "localhost,", *args, "firmware_flash.yml"],
        cwd=ANSIBLE,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


@pytest.mark.parametrize("extra", [[], ["-e", "target=localhost"]])
def test_syntax_check_passes_with_and_without_target(extra):
    done = playbook("--syntax-check", *extra)
    assert done.returncode == 0, output(done)


@pytest.mark.parametrize("target", [{}, {"target": ""}, {"target": "  "}])
def test_run_without_target_is_refused_before_any_role_task(tmp_path, target):
    extra = {"firmware_hex": str(tmp_path / "x.hex"), "firmware_sha256": HEX_SHA, **target}
    done = playbook("-c", "local", "-e", json.dumps(extra))
    assert done.returncode != 0
    assert "pass -e target=" in output(done)
    assert GUARD not in output(done)
    assert "firmware_flash :" not in output(done)
