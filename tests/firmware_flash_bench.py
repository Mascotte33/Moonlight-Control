import json
import os
import pty
import signal
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "infra/ansible/roles/firmware_flash/files/moonlight-firmware-flash.py"

SYSTEMCTL = """#!{python}
import json, os, sys
log = os.environ["STUB_LOG"]
prior = open(log).read().splitlines() if os.path.exists(log) else []
after_stop = bool(prior) and json.loads(prior[-1])[-2] == "stop"
with open(log, "a") as f:
    f.write(json.dumps(["systemctl", *sys.argv[1:]]) + "\\n")
verb = sys.argv[-2]
if verb == "stop":
    sys.exit(int(os.environ.get("STUB_STOP_RC", "0")))
if verb == "is-active":
    state = os.environ.get("STUB_STATE", "inactive")
    print(state if after_stop else os.environ.get("STUB_BEFORE", "active"))
    sys.exit(0)
if verb == "start" and os.environ.get("STUB_START_HANG"):
    import time
    open(log + ".pid", "w").write(str(os.getpid()))
    time.sleep(30)
sys.exit(int(os.environ.get("STUB_START_RC", "0")))
"""

AVRDUDE = """#!{python}
import json, os, sys
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(json.dumps(["avrdude", *sys.argv[1:]]) + "\\n")
mode = os.environ.get("STUB_AVRDUDE", "ok")
port = os.environ["STUB_PORT"]
if mode == "vanish":
    os.unlink(port)
if mode == "silent":
    os.unlink(port)
    os.symlink(os.environ["STUB_SILENT"], port)
if mode == "hang":
    import time
    open(os.environ["STUB_LOG"] + ".pid", "w").write(str(os.getpid()))
    time.sleep(30)
sys.exit(1 if mode == "fail" else 0)
"""


class Bench:
    def __init__(self, tmp_path: Path, bootloader: bool = True):
        self.tmp = tmp_path
        self.hex = tmp_path / "moonlight.hex"
        self.hex.write_text(":00000001FF\n")
        self.boot_dir = tmp_path / "dev"
        self.boot_dir.mkdir()
        self.calls_log = tmp_path / "calls.jsonl"
        self.firmware_log = tmp_path / "firmware.log"
        self.port = tmp_path / "moonlight-arduino"
        for name, body in (("systemctl", SYSTEMCTL), ("avrdude", AVRDUDE)):
            stub = tmp_path / name
            stub.write_text(body.format(python=sys.executable))
            stub.chmod(0o755)
        argv = [sys.executable, "-m", "mlc.sim.fake_arduino", "--log", str(self.firmware_log)]
        if bootloader:
            argv += ["--bootloader", str(self.boot_dir / "ttyACM9")]
        self.proc = subprocess.Popen(  # noqa: S603 - test argv
            argv, cwd=REPO, stdout=subprocess.PIPE, text=True, start_new_session=True
        )
        self.tty = self.proc.stdout.readline().strip()
        self.port.symlink_to(self.tty)
        self.silent_master, silent_slave = pty.openpty()
        self.silent = os.ttyname(silent_slave)
        os.close(silent_slave)
        self.env = {
            **os.environ,
            "STUB_LOG": str(self.calls_log),
            "STUB_PORT": str(self.port),
            "STUB_SILENT": self.silent,
        }

    def close(self):
        os.killpg(self.proc.pid, signal.SIGTERM)
        self.proc.wait(5)
        os.close(self.silent_master)

    def argv(self, *extra: str) -> list[str]:
        return [
            sys.executable,
            "-I",
            str(SCRIPT),
            "--hex",
            str(self.hex),
            "--port",
            str(self.port),
            "--systemctl",
            str(self.tmp / "systemctl") + " --user",
            "--avrdude",
            str(self.tmp / "avrdude"),
            "--bootloader-glob",
            str(self.boot_dir / "ttyACM*"),
            "--return-timeout",
            "2",
            "--reply-timeout",
            "1",
            *extra,
        ]

    def run(self, *extra: str, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run(  # noqa: S603 - test argv
            self.argv(*extra),
            env={**self.env, **env},
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def calls(self) -> list[list[str]]:
        if not self.calls_log.exists():
            return []
        return [json.loads(line) for line in self.calls_log.read_text().splitlines()]

    def systemctl_verbs(self) -> list[str]:
        return [c[-2] for c in self.calls() if c[0] == "systemctl"]

    def avrdude_calls(self) -> list[list[str]]:
        return [c for c in self.calls() if c[0] == "avrdude"]

    def firmware(self) -> list[str]:
        if not self.firmware_log.exists():
            return []
        return self.firmware_log.read_text().splitlines()
