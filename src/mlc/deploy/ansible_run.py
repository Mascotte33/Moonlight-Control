from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

PLAYBOOKS = {"bot": "bot_release.yml", "agent": "agent_service.yml"}
REF_VARS = {"bot": "bot_release_ref", "agent": "agent_ref"}
ROLLBACK_VARS = {"bot": "bot_release_rollback", "agent": "agent_rollback"}
BOT_UNIT = "moonlight-bot"
START_BOT = (
    "u={{ base_autologin_user | default('mascotte') | quote }}; "
    'runuser -u "$u" -- env XDG_RUNTIME_DIR=/run/user/$(id -u "$u") '
    f"systemctl --user start {BOT_UNIT}"
)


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

    def start_bot(self, host: str) -> int:
        return self._run(
            [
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
                START_BOT,
            ]
        )
