import shutil
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest
import uvicorn

from mlc.agent.app import create_app
from mlc.agent.dashboard_route import DASHBOARD_DIR
from mlc.hil.dashboard_check import dashboard_problems, main


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture
def site(tmp_path):
    shutil.copytree(DASHBOARD_DIR, tmp_path / "dashboard")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield tmp_path / "dashboard", f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_the_real_agent_passes_without_a_token(tmp_path):
    app = create_app(tmp_path / "state.json", token="t" * 32)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 20
        while not server.started:
            assert thread.is_alive() and time.monotonic() < deadline
            time.sleep(0.02)
        port = server.servers[0].sockets[0].getsockname()[1]
        assert dashboard_problems(f"http://127.0.0.1:{port}") == []
    finally:
        server.should_exit = True
        thread.join(10)


def test_a_missing_asset_fails(site):
    folder, url = site
    (folder / "estop.js").unlink()
    problems = dashboard_problems(url)
    assert len(problems) == 1
    assert "estop.js" in problems[0]


def test_an_empty_asset_fails(site):
    folder, url = site
    (folder / "app.js").write_text("")
    assert dashboard_problems(url) == [f"{url}/dashboard/app.js: empty"]


def test_a_page_without_the_estop_button_fails(site):
    folder, url = site
    index = folder / "index.html"
    index.write_text(index.read_text().replace('id="estop"', 'id="other"'))
    assert dashboard_problems(url) == [f"{url}/dashboard/: no E-STOP button"]


def test_a_missing_page_fails_the_command(site, capsys):
    folder, url = site
    shutil.rmtree(folder)
    with pytest.raises(SystemExit) as exit_info:
        main([url])
    assert exit_info.value.code == 1
    assert "FAIL" in capsys.readouterr().out


def test_the_command_passes_on_a_complete_dashboard(site, capsys):
    with pytest.raises(SystemExit) as exit_info:
        main([site[1]])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out.startswith("PASS")


def test_the_command_needs_one_url():
    with pytest.raises(SystemExit, match="usage"):
        main([])
