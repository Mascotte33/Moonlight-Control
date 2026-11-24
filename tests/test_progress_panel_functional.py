import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts" / "agents" / "progress-snapshot.py"


def test_snapshot_lists_every_real_feature_file_without_gh(tmp_path):
    out = subprocess.run(  # noqa: S603 - fixed argv, repo script
        [sys.executable, "-I", str(SCRIPT), str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    ).stdout
    data = json.loads(out)
    slugs = {f["slug"] for f in data["features"]}
    on_disk = {p.stem for p in (ROOT / "verify" / "features").glob("*.md") if p.stem != "README"}
    assert on_disk <= slugs
    assert "progress-panel" in slugs
    assert isinstance(data["timeline"], list)


def test_panel_server_binds_loopback_only():
    text = (ROOT / "scripts" / "agents" / "serve-panel.ps1").read_text()
    assert "http://127.0.0.1:" in text
    assert "0.0.0.0" not in text  # noqa: S104 - asserting absence
    assert "http://+:" not in text and "http://*:" not in text
