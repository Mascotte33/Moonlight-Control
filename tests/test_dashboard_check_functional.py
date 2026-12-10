import re
import socket

from test_dashboard_check import site  # noqa: F401 - reuse fixture

from mlc.hil import dashboard_check
from mlc.hil.dashboard_check import dashboard_problems


def test_a_page_without_any_script_fails(site):  # noqa: F811
    folder, url = site
    index = folder / "index.html"
    index.write_text(re.sub(r"<script[^>]*></script>", "", index.read_text()))
    assert f"{url}/dashboard/: no script" in dashboard_problems(url)


def test_a_binary_asset_is_a_problem_not_a_crash(site):  # noqa: F811
    folder, url = site
    (folder / "app.js").write_bytes(b"\xff\xfe\x00\x80")
    assert any("app.js" in p for p in dashboard_problems(url))


def test_a_hung_agent_times_out_as_a_problem(monkeypatch):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    real = dashboard_check.urllib.request.urlopen
    monkeypatch.setattr(
        dashboard_check.urllib.request, "urlopen", lambda u, timeout: real(u, timeout=0.5)
    )
    try:
        problems = dashboard_problems(f"http://127.0.0.1:{srv.getsockname()[1]}")
    finally:
        srv.close()
    assert len(problems) == 1
