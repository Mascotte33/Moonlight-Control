"""Functional coverage for PR #234: mlc-verify gives a respawned agent the same env as launch."""

import importlib.util
import os
from importlib.machinery import SourceFileLoader
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "verify" / "scripts" / "mlc-verify"


class _NoCurrentLink:
    def exists(self) -> bool:
        return False

    def is_symlink(self) -> bool:
        return False

    def symlink_to(self, target) -> None:
        return None


def _load_mlc_verify():
    loader = SourceFileLoader("mlc_verify", str(SCRIPT))
    spec = importlib.util.spec_from_loader("mlc_verify", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_respawned_agent_gets_the_same_env_as_launch(tmp_path, monkeypatch) -> None:
    for key in [k for k in os.environ if k.startswith("MLC_")]:
        monkeypatch.delenv(key, raising=False)
    mv = _load_mlc_verify()
    spawned: list[tuple[list[str], dict]] = []

    def fake_spawn(cmd, log, env) -> int:
        spawned.append((list(cmd), dict(env)))
        return 4242

    monkeypatch.setattr(mv, "ROOT", tmp_path)
    monkeypatch.setattr(mv, "CURRENT", _NoCurrentLink())
    monkeypatch.setattr(mv, "EVIDENCE", tmp_path / "evidence")
    monkeypatch.setattr(mv, "spawn", fake_spawn)
    monkeypatch.setattr(mv, "health_ok", lambda m: True)
    monkeypatch.setattr(mv, "firmware_tty", lambda out: "/dev/pts/0")
    mv.launch("hunt")
    launch_cmd, launch_env = next(s for s in spawned if s[0][-1] == "mlc-agent")
    run_dir = Path(launch_env["MLC_STATE_FILE"]).parent
    m = {"dir": str(run_dir), "port": int(launch_env["MLC_PORT"]), "pids": {}}
    mv.respawn_agent(m)
    respawn_cmd, respawn_env = spawned[-1]
    assert respawn_cmd[-1] == "mlc-agent"
    launch_mlc = {k: v for k, v in launch_env.items() if k.startswith("MLC_")}
    respawn_mlc = {k: v for k, v in respawn_env.items() if k.startswith("MLC_")}
    assert "MLC_TOKEN" in launch_mlc
    assert respawn_mlc == launch_mlc
