import os
import subprocess
from pathlib import Path

STATUS = Path(__file__).resolve().parent.parent / "scripts" / "agents" / "builder-status.sh"


def test_builder_status_survives_malformed_and_empty_logs(tmp_path):
    (tmp_path / "mlc-builder-3.log").write_text("START 100\nnot json\n[1,2]\n")
    (tmp_path / "mlc-builder-4.log").write_text("")
    big = '{"type":"assistant","text":"' + "y" * 3000 + '"}'
    (tmp_path / "mlc-builder-5.log").write_text(f"START 100\n{big}\n")
    env = {**os.environ, "HOME": str(tmp_path)}
    r = subprocess.run(  # noqa: S603 - fixed script path
        ["/bin/bash", str(STATUS)], env=env, capture_output=True, text=True, check=True
    )
    assert "TURNS 3 0" in r.stdout
    assert "TURNS 4 0" in r.stdout
    assert all(len(line) < 420 for line in r.stdout.splitlines() if line.startswith("LAST 5 "))
    assert "TURNS 5 1" in r.stdout
