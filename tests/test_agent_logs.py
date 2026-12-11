import io
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mlc.agent import logs
from mlc.agent.app import create_app

TOKEN = "l" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def client(tmp_path, log_file):
    return TestClient(create_app(tmp_path / "state.json", token=TOKEN, log_file=log_file))


def write_lines(path, count):
    path.write_text("".join(f"line {i}\n" for i in range(count)))
    return path


def get_logs(tmp_path, log_file, query=""):
    return client(tmp_path, log_file).get(f"/logs{query}", headers=AUTH)


def test_default_returns_last_200_lines(tmp_path):
    response = get_logs(tmp_path, write_lines(tmp_path / "bot.log", 500))
    assert response.status_code == 200
    body = response.json()
    assert body["lines"] == [f"line {i}" for i in range(300, 500)]
    assert body["truncated"] is False


def test_lines_parameter_selects_tail(tmp_path):
    body = get_logs(tmp_path, write_lines(tmp_path / "bot.log", 50), "?lines=3").json()
    assert body["lines"] == ["line 47", "line 48", "line 49"]


def test_maximum_2000_lines(tmp_path):
    body = get_logs(tmp_path, write_lines(tmp_path / "bot.log", 3000), "?lines=2000").json()
    assert len(body["lines"]) == 2000 and body["lines"][0] == "line 1000"


def test_short_file_returns_all_lines_and_last_line_without_newline(tmp_path):
    path = tmp_path / "bot.log"
    path.write_text("a\r\nb\nc")
    reply = {"lines": ["a", "b", "c"], "truncated": False, "partial": True}
    assert get_logs(tmp_path, path).json() == reply


def test_empty_file_returns_no_lines(tmp_path):
    path = tmp_path / "bot.log"
    path.write_bytes(b"")
    assert get_logs(tmp_path, path).json() == {"lines": [], "truncated": False}


@pytest.mark.parametrize(
    "query", ["?lines=0", "?lines=-1", "?lines=2001", "?lines=abc", "?lines=1.5"]
)
def test_bad_lines_returns_422(tmp_path, query):
    assert get_logs(tmp_path, write_lines(tmp_path / "bot.log", 5), query).status_code == 422


def test_missing_file_returns_404(tmp_path):
    response = get_logs(tmp_path, tmp_path / "absent.log")
    assert response.status_code == 404
    assert str(tmp_path) not in response.text


def test_unconfigured_log_file_returns_503(tmp_path):
    assert get_logs(tmp_path, None).status_code == 503


def test_directory_returns_503(tmp_path):
    assert get_logs(tmp_path, tmp_path).status_code == 503


def test_fifo_returns_503_without_blocking(tmp_path):
    fifo = tmp_path / "bot.log"
    os.mkfifo(fifo)
    assert get_logs(tmp_path, fifo).status_code == 503


def test_permission_error_returns_503(tmp_path, monkeypatch):
    def deny(*_args, **_kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(os, "open", deny)
    assert get_logs(tmp_path, tmp_path / "bot.log").status_code == 503


def test_invalid_utf8_is_replaced_not_failed(tmp_path):
    path = tmp_path / "bot.log"
    path.write_bytes(b"ok\n\xff\xfebad\xc3\n")
    response = get_logs(tmp_path, path)
    assert response.status_code == 200
    assert response.json()["lines"] == ["ok", "��bad�"]


def test_request_cannot_choose_the_path(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("secret\n")
    log = write_lines(tmp_path / "bot.log", 2)
    query = f"?path={secret}&file={secret}&log_file=../secret.txt&MLC_LOG_FILE={secret}"
    assert get_logs(tmp_path, log, query).json()["lines"] == ["line 0", "line 1"]
    schema = client(tmp_path, log).get("/openapi.json", headers=AUTH).json()
    params = schema["paths"]["/logs"]["get"]["parameters"]
    assert [p["name"] for p in params] == ["lines"]


def test_requires_token(tmp_path):
    response = client(tmp_path, write_lines(tmp_path / "bot.log", 2)).get("/logs")
    assert response.status_code == 401


class CountingReader(io.BufferedReader):
    read_bytes = 0

    def read(self, size=-1):
        data = super().read(size)
        CountingReader.read_bytes += len(data)
        return data


def counting_fdopen(fd, mode="r", *_args, **_kwargs):
    assert mode == "rb"
    return CountingReader(io.FileIO(fd, "r"))


def test_reads_only_the_tail_of_a_large_file(tmp_path, monkeypatch):
    path = tmp_path / "bot.log"
    with path.open("wb") as handle:
        handle.write((b"x" * 99 + b"\n") * 200_000)
    CountingReader.read_bytes = 0
    monkeypatch.setattr(os, "fdopen", counting_fdopen)
    body = get_logs(tmp_path, path, "?lines=10").json()
    assert body["lines"] == ["x" * 99] * 10
    assert 0 < CountingReader.read_bytes <= logs.BLOCK_BYTES


def test_huge_line_without_newline_is_capped(tmp_path, monkeypatch):
    path = tmp_path / "bot.log"
    path.write_bytes(b"y" * (logs.MAX_TAIL_BYTES * 3))
    CountingReader.read_bytes = 0
    monkeypatch.setattr(os, "fdopen", counting_fdopen)
    body = get_logs(tmp_path, path).json()
    assert CountingReader.read_bytes == logs.MAX_TAIL_BYTES
    assert body["truncated"] is True
    assert body["lines"] == ["y" * logs.MAX_TAIL_BYTES]


def test_tail_read_does_not_start_inside_a_line(tmp_path):
    path = tmp_path / "bot.log"
    path.write_bytes(b"".join(f"{i:06d}".encode() + b"z" * 1000 + b"\n" for i in range(300)))
    lines, truncated, _ = logs.read_tail(path, 120)
    assert not truncated
    assert [line[:6] for line in lines] == [f"{i:06d}" for i in range(180, 300)]
    assert all(len(line) == 1006 for line in lines)


def test_log_file_comes_from_mlc_log_file_env():
    assert logs.log_file_from_env({"MLC_LOG_FILE": "/var/log/bot.log"}) == Path("/var/log/bot.log")
    assert logs.log_file_from_env({}) is None
    assert logs.log_file_from_env({"MLC_LOG_FILE": ""}) is None
