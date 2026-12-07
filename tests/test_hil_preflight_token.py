from fastapi.testclient import TestClient

from mlc.agent.app import create_app
from mlc.hil import preflight
from mlc.sim.fake_bot import FakeBot, write_state_file

TOKEN = "hil-" + "h" * 44


class Reply:
    def __init__(self, response):
        self.body = response.content

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body


def agent_opener(client):
    def urlopen(request, timeout):
        response = client.get(request.full_url, headers=dict(request.header_items()))
        response.raise_for_status()
        return Reply(response)

    return urlopen


def test_hil_fetch_sends_mlc_token_to_the_agent(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    write_state_file(path, FakeBot().step())
    client = TestClient(create_app(path, token=TOKEN), base_url="http://127.0.0.1")
    monkeypatch.setattr(preflight.urllib.request, "urlopen", agent_opener(client))
    monkeypatch.setenv("MLC_TOKEN", TOKEN)
    result = preflight.live_mode_off("http://127.0.0.1", env={"MLC_LIVE_MODE": "false"})
    assert result["ok"], result


def test_hil_fetch_without_token_is_refused(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    write_state_file(path, FakeBot().step())
    client = TestClient(create_app(path, token=TOKEN), base_url="http://127.0.0.1")
    monkeypatch.setattr(preflight.urllib.request, "urlopen", agent_opener(client))
    monkeypatch.delenv("MLC_TOKEN", raising=False)
    result = preflight.live_mode_off("http://127.0.0.1", env={"MLC_LIVE_MODE": "false"})
    assert not result["ok"]
