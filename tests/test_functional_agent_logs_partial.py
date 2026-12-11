import pytest
from fastapi.testclient import TestClient

from mlc.agent import logs
from mlc.agent.app import create_app

TOKEN = "f" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def get(tmp_path, path):
    client = TestClient(create_app(tmp_path / "state.json", token=TOKEN, log_file=path))
    return client.get("/logs", headers=AUTH)


@pytest.mark.parametrize("content", [b"", b"\n", b"a\n", b"a\r\n", b"a\nb\n"])
def test_terminated_or_empty_log_has_no_partial_key(tmp_path, content):
    path = tmp_path / "bot.log"
    path.write_bytes(content)
    assert "partial" not in get(tmp_path, path).json()


def test_capped_huge_unterminated_line_is_flagged(tmp_path):
    path = tmp_path / "bot.log"
    path.write_bytes(b"x" * (logs.MAX_TAIL_BYTES + 10))
    body = get(tmp_path, path).json()
    assert body["partial"] is True
    assert len(body["lines"]) == 1


def test_partial_flag_survives_other_errors_unchanged(tmp_path):
    assert get(tmp_path, tmp_path / "missing.log").status_code == 404
