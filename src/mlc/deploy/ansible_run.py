from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

PLAYBOOKS = {"bot": "bot_release.yml", "agent": "agent_service.yml"}
REF_VARS = {"bot": "bot_release_ref", "agent": "agent_ref"}
ROLLBACK_VARS = {"bot": "bot_release_rollback", "agent": "agent_rollback"}
BOT_UNIT = "moonlight-bot"
AS_BOT_USER = (
    "u={{ base_autologin_user | default('mascotte') | quote }}; "
    'runuser -u "$u" -- env XDG_RUNTIME_DIR=/run/user/$(id -u "$u") '
)
START_BOT = f"{AS_BOT_USER}systemctl --user start {BOT_UNIT}"
STOP_BOT = f"{AS_BOT_USER}systemctl --user stop {BOT_UNIT}"
BOT_JOURNAL = f"{AS_BOT_USER}journalctl --user -u {BOT_UNIT} -n 60 --no-pager -o short-iso"


@dataclass(frozen=True)
class Ansible:
    inventory: Path
    playbook_dir: Path

    def _run(self, argv: list[str]) -> int:
        print("mlc-deploy: running " + " ".join(argv), flush=True)
        try:
            return subprocess.run(argv, cwd=self.playbook_dir, check=False).returncode  # noqa: S603 - argv built here, no shell
        except OSError as exc:
            print(f"mlc-deploy: could not run {argv[0]}: {exc}", flush=True)
            return 127

    def _playbook(self, kind: str, host: str, extra: dict) -> int:
        return self._run(
            [
                "ansible-playbook",
                "-i",
                str(self.inventory),
                PLAYBOOKS[kind],
                "--limit",
                host,
                "-e",
                json.dumps(extra),
            ]
        )

    def deploy(self, kind: str, host: str, ref: str) -> int:
        return self._playbook(kind, host, {REF_VARS[kind]: ref})

    def rollback(self, kind: str, host: str) -> int:
        return self._playbook(kind, host, {ROLLBACK_VARS[kind]: True})

    def _shell(self, host: str, command: str) -> list[str]:
        return [
            "ansible",
            host,
            "-i",
            str(self.inventory),
            "--playbook-dir",
            str(self.playbook_dir),
            "-b",
            "-m",
            "ansible.builtin.shell",
            "-a",
            command,
        ]

    def start_bot(self, host: str) -> int:
        return self._run(self._shell(host, START_BOT))

    def stop_bot(self, host: str) -> int:
        return self._run(self._shell(host, STOP_BOT))

    def bot_journal(self, host: str) -> str:
        try:
            done = subprocess.run(  # noqa: S603 - argv built here, no shell
                self._shell(host, BOT_JOURNAL),
                cwd=self.playbook_dir,
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as exc:
            return f"could not run ansible: {exc}"
        return done.stdout + done.stderr
