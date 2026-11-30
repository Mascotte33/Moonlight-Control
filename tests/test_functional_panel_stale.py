import re

from test_panel_stale import env, panel_data, pwsh, run_writer, status  # noqa: F401 - fixture reuse


@pwsh
def test_repeated_failures_keep_original_since_and_single_stale_key(env):  # noqa: F811
    environ, stub, state = env
    run_writer(environ)
    since = panel_data(state)["updated"]
    (stub / "fail").write_text("")
    run_writer(environ)
    run_writer(environ)
    text = (state / "panel-data.js").read_text()
    assert len(re.findall(r'"stale":', text)) == 1
    assert panel_data(state)["stale"]["since"] == since
    assert len(re.findall(r'"stale":', (state / "status.json").read_text())) == 1
    assert status(state)["stale"]["since"] == since


@pwsh
def test_late_failure_on_comments_read_keeps_previous_files(env):  # noqa: F811
    environ, stub, state = env
    run_writer(environ)
    good = panel_data(state)
    (stub / "comments.json").write_text("not json")
    run_writer(environ)
    data = panel_data(state)
    assert data.pop("stale")["reason"]
    assert data == good


@pwsh
def test_invalid_json_on_first_read_keeps_previous_files(env):  # noqa: F811
    environ, stub, state = env
    run_writer(environ)
    good = panel_data(state)
    (stub / "issues_open.json").write_text("<html>502</html>")
    run_writer(environ)
    data = panel_data(state)
    assert data.pop("stale")["reason"]
    assert data == good
