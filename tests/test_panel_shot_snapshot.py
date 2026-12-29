import json
import runpy

from test_panel_stale import ROOT


def test_snapshot_does_not_replace_the_board_or_progress(tmp_path):
    cache, site = tmp_path / "cache", tmp_path / "site"
    cache.mkdir()
    site.mkdir()
    (cache / "board.json").write_text(json.dumps({"columns": ["kept"]}))
    snapshot = {"board": None, "progress": None, "agents": ["kept"]}
    (cache / "snapshot.json").write_text(json.dumps(snapshot))
    runpy.run_path(str(ROOT / "verify/scripts/mlc-panel-shot"))["build_site"](cache, site)
    status = json.loads((site / "status.json").read_text())
    assert status["board"] == {"columns": ["kept"]}
    assert "features" in status["progress"]
    assert status["agents"] == ["kept"]
