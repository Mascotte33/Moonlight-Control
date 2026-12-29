import urllib.error
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_panel_refresh_functional import panel, refresh_limit, request, wait_until  # noqa: F401 - fixtures


def run_count(state):
    runs = state / "runs.txt"
    return len(runs.read_text().split()) if runs.exists() else 0


def status_of(url, method="GET", timeout=10):
    try:
        return request(url, method, timeout)[0]
    except urllib.error.HTTPError as error:
        return error.code


def test_hung_rebuild_does_not_hold_back_other_routes(panel):  # noqa: F811
    url, state = panel
    (state / "panel.html").write_text("page")
    shot = state / "evidence" / "pr-1" / "run"
    shot.mkdir(parents=True)
    (shot / "a.png").write_bytes(b"png")
    with ThreadPoolExecutor(1) as pool:
        try:
            click = pool.submit(request, url + "/refresh", "POST", 60)
            wait_until(lambda: run_count(state) == 1)
            assert request(url + "/") == (200, b"page")
            assert request(url + "/evidence/pr-1/run/a.png") == (200, b"png")
            assert status_of(url + "/missing.json") == 404
            assert status_of(url + "/refresh") == 404
            assert not click.done()
        finally:
            (state / "finish").touch()
        assert click.result() == (200, b"ok")
    assert run_count(state) == 1


def test_caller_that_gives_up_does_not_break_the_server(panel):  # noqa: F811
    url, state = panel
    with pytest.raises(OSError):
        request(url + "/refresh", "POST", 1)
    wait_until(lambda: run_count(state) == 1)
    with ThreadPoolExecutor(1) as pool:
        try:
            patient = pool.submit(request, url + "/refresh", "POST", 60)
            assert request(url + "/status.json") == (200, b"{}")
        finally:
            (state / "finish").touch()
        assert patient.result() == (200, b"ok")
    assert request(url + "/status.json") == (200, b"{}")
    before = run_count(state)
    assert request(url + "/refresh", "POST", 60) == (200, b"ok")
    assert run_count(state) == before + 1


def test_failing_writer_releases_the_caller_and_the_next_click_reruns(panel, tmp_path):  # noqa: F811
    url, state = panel
    writer = tmp_path / "agent scripts" / "write-panel.ps1"
    writer.write_text(writer.read_text() + 'throw "boom"\n')
    (state / "finish").touch()
    for expected in (1, 2):
        assert status_of(url + "/refresh", "POST", 60) == 500
        assert run_count(state) == expected
        assert request(url + "/status.json") == (200, b"{}")
