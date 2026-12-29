import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from mlc.agent.app import create_app
from mlc.agent.auth import WS_AUTH_PROTOCOL
from mlc.sim.fake_bot import FakeBot, write_state_file

TOKEN = "dash-" + "y" * 40
STATIC = Path(__file__).resolve().parents[1] / "src" / "mlc" / "agent" / "dashboard"


@pytest.fixture
def client(tmp_path):
    path = tmp_path / "state.json"
    write_state_file(path, FakeBot().step())
    return TestClient(create_app(path, token=TOKEN))


@pytest.mark.parametrize("path", ["/dashboard", "/dashboard/", "/dashboard/app.js"])
def test_dashboard_static_files_load_without_token(client, path):
    reply = client.get(path)
    assert reply.status_code == 200
    assert TOKEN not in reply.text


def test_dashboard_page_is_html_with_the_token_form(client):
    reply = client.get("/dashboard/")
    assert reply.headers["content-type"].startswith("text/html")
    assert 'id="token"' in reply.text


@pytest.mark.parametrize("path", ["/state", "/logs", "/screenshot", "/openapi.json"])
def test_api_still_needs_the_token_next_to_the_dashboard(client, path):
    assert client.get(path).status_code == 401


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_only_reads_of_the_dashboard_are_public(client, method):
    assert client.request(method, "/dashboard/").status_code == 401


@pytest.mark.parametrize(
    "path", ["/dashboardx", "/dashboard-state", "/dashboard/../state", "/dashboard/%2e%2e/state"]
)
def test_dashboard_prefix_does_not_open_other_paths(client, path):
    reply = client.get(path)
    assert reply.status_code in (401, 404)
    assert '"snapshot"' not in reply.text


def test_ws_accepts_the_token_as_subprotocol_and_echoes_only_the_marker(client):
    with client.websocket_connect("/ws/state", subprotocols=[WS_AUTH_PROTOCOL, TOKEN]) as ws:
        assert ws.accepted_subprotocol == WS_AUTH_PROTOCOL
        assert ws.receive_json()["status"] == "ok"


def test_ws_with_header_token_still_works_without_subprotocol(client):
    with client.websocket_connect("/ws/state", headers={"Authorization": f"Bearer {TOKEN}"}) as ws:
        assert ws.accepted_subprotocol is None
        assert ws.receive_json()["status"] == "ok"


@pytest.mark.parametrize(
    "offered",
    [
        [WS_AUTH_PROTOCOL, "wrong-" + "z" * 40],
        [WS_AUTH_PROTOCOL],
        [TOKEN, WS_AUTH_PROTOCOL],
        [TOKEN],
        ["other", TOKEN],
        [WS_AUTH_PROTOCOL, TOKEN[:-1]],
    ],
)
def test_ws_refuses_a_bad_subprotocol_token(client, offered):
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect("/ws/state", subprotocols=offered):
            pass
    assert refused.value.code == 1008


def test_token_input_cannot_be_submitted_into_the_url():
    page = (STATIC / "index.html").read_text()
    token_input = re.search(r"<input[^>]*id=\"token\"[^>]*>", page).group(0)
    assert "name=" not in token_input
    assert "form-action 'none'" in page


def test_the_early_estop_script_blocks_and_comes_before_every_other_script():
    html = (Path(__file__).parents[1] / "src/mlc/agent/dashboard/index.html").read_text()
    head, _ = html.split('<button id="estop"')
    scripts = re.findall(r"<script [^>]*>", head)
    assert scripts[0] == '<script src="early_estop.js">'
    assert '<script src="estop.js" defer>' in scripts[1:]
    assert all(" defer>" in script for script in scripts[1:])


def test_dashboard_script_keeps_the_token_in_session_storage_only():
    script = (STATIC / "app.js").read_text()
    assert "sessionStorage" in script
    for leak in ("localStorage", "document.cookie", "console.", "?token", "&token"):
        assert leak not in script
