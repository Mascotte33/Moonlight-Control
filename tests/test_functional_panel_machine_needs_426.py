import json
import re
import runpy
import subprocess
import sys

import pytest
from test_panel_machine_needs import render
from test_panel_stale import ROOT, env, pwsh, run_writer  # noqa: F401 - env fixture

pytestmark = pwsh


def issue(number, *labels):
    return {
        "number": number,
        "title": f"Machine work {number}",
        "labels": [{"name": name} for name in labels],
        "html_url": f"https://x/issues/{number}",
    }


def written_status(env, *issues):  # noqa: F811
    environ, stub, state = env
    (stub / "issues_open.json").write_text(json.dumps([list(issues)]))
    run_writer(environ)
    return json.loads((state / "status.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("count", [1, 3])
def test_written_status_keeps_waiting_machine_issues_off_needs_you(env, count):  # noqa: F811
    rows = [issue(20 + n, "machine", "blocked") for n in range(count)]
    view = render(written_status(env, *rows))
    assert view["needs"] == []
    assert view["task"] == f"{count} machine issue(s) open"
    assert "Ready" in view["chip"]
    assert "In progress" not in view["chip"]


def test_written_status_lists_each_needs_human_machine_issue_once(env):  # noqa: F811
    status = written_status(
        env,
        issue(30, "machine"),
        issue(31, "machine", "needs-human", "in-progress"),
        issue(32, "machine", "needs-human"),
    )
    view = render(status)
    assert len(view["needs"]) == 2, view["needs"]
    assert view["links"] == ["https://x/issues/31", "https://x/issues/32"]
    for number, text in zip((31, 32), view["needs"], strict=True):
        assert f"Issue #{number} Machine work {number}" in text
    assert view["task"] == "3 machine issue(s) open"
    assert not [n for n in view["needs"] if n.startswith("Machine operator")]


def test_panel_shot_renders_a_written_snapshot_on_the_first_tab(env, tmp_path, monkeypatch):  # noqa: F811
    status = written_status(env, issue(40, "machine"), issue(41, "machine", "needs-human"))
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "snapshot.json").write_text(json.dumps(status))
    out = tmp_path / "shot.png"
    main = runpy.run_path(str(ROOT / "verify/scripts/mlc-panel-shot"))["main"]
    tabs = []
    monkeypatch.setitem(main.__globals__, "shoot", lambda url, out, tab: tabs.append(tab))
    main([str(cache), str(out)])
    panel = (ROOT / "scripts/agents/panel.html").read_text(encoding="utf-8")
    assert tabs == re.findall(r'role="tab" id="tab-btn-(\w+)"', panel)[:1]
    subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, str(ROOT / "verify/scripts/mlc-panel-shot"), str(cache), str(out)],
        check=True,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert out.read_bytes().startswith(b"\x89PNG")


def test_panel_shot_keeps_written_fields_and_lets_cache_files_win(env, tmp_path):  # noqa: F811
    status = written_status(env, issue(42, "machine", "needs-human"))
    cache, site = tmp_path / "cache", tmp_path / "site"
    cache.mkdir()
    site.mkdir()
    (cache / "snapshot.json").write_text(json.dumps({**status, "stale": {"from": "snapshot"}}))
    build_site = runpy.run_path(str(ROOT / "verify/scripts/mlc-panel-shot"))["build_site"]

    build_site(cache, site)
    built = json.loads((site / "status.json").read_text())
    assert built["updated_at"] == status["updated_at"]
    assert built["agents"] == status["agents"]
    assert built["needs_you"] == status["needs_you"]
    assert built["board"] == status["board"]
    assert built["stale"] == {"from": "snapshot"}

    (cache / "stale.json").write_text(json.dumps({"from": "file"}))
    build_site(cache, site)
    assert json.loads((site / "status.json").read_text())["stale"] == {"from": "file"}
