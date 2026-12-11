import os
import threading
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from mlc.agent import app as agent_app
from mlc.agent import logs
from mlc.agent.app import create_app

TOKEN = "f" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def get(tmp_path, log_file, query=""):
    client = TestClient(create_app(tmp_path / "state.json", token=TOKEN, log_file=log_file))
    return client.get(f"/logs{query}", headers=AUTH)


def run_main(monkeypatch, tmp_path, log_env):
    captured = {}

    def fake_run(app, host, port, **_):
        captured["app"], captured["host"] = app, host

    monkeypatch.setattr(uvicorn, "run", fake_run)
    monkeypatch.setenv("MLC_TOKEN", TOKEN)
    monkeypatch.setenv("MLC_STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.delenv("MLC_BIND", raising=False)
    for name in ("MLC_TELEGRAM_TOKEN", "MLC_TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(name, raising=False)
    if log_env is None:
        monkeypatch.delenv("MLC_LOG_FILE", raising=False)
    else:
        monkeypatch.setenv("MLC_LOG_FILE", log_env)
    agent_app.main()
    return captured


def test_main_reads_log_path_from_environment_only(monkeypatch, tmp_path):
    log = tmp_path / "bot.log"
    log.write_text("from env\n")
    other = tmp_path / "other.log"
    other.write_text("other\n")
    captured = run_main(monkeypatch, tmp_path, str(log))
    assert captured["host"] == "127.0.0.1"
    client = TestClient(captured["app"])
    query = f"?lines=5&path={other}&log_file={other}"
    assert client.get(f"/logs{query}", headers=AUTH).json()["lines"] == ["from env"]


@pytest.mark.parametrize("value", [None, ""])
def test_main_without_log_env_returns_503(monkeypatch, tmp_path, value):
    captured = run_main(monkeypatch, tmp_path, value)
    assert TestClient(captured["app"]).get("/logs", headers=AUTH).status_code == 503


def test_dangling_symlink_returns_404(tmp_path):
    link = tmp_path / "bot.log"
    link.symlink_to(tmp_path / "nowhere.log")
    assert get(tmp_path, link).status_code == 404


def test_unreadable_file_returns_503_without_leaking_path(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root ignores file modes")
    path = tmp_path / "bot.log"
    path.write_text("secret\n")
    path.chmod(0)
    try:
        response = get(tmp_path, path)
    finally:
        path.chmod(0o600)
    assert response.status_code == 503
    assert str(tmp_path) not in response.text


def test_path_component_not_a_directory_is_an_error_not_a_crash(tmp_path):
    parent = tmp_path / "file"
    parent.write_text("x")
    assert get(tmp_path, parent / "bot.log").status_code in (404, 503)


def test_char_device_is_rejected(tmp_path):
    assert get(tmp_path, Path("/dev/zero")).status_code == 503


def test_file_removed_after_start_then_restored(tmp_path):
    path = tmp_path / "bot.log"
    path.write_text("one\n")
    client = TestClient(create_app(tmp_path / "state.json", token=TOKEN, log_file=path))
    assert client.get("/logs", headers=AUTH).json()["lines"] == ["one"]
    path.unlink()
    assert client.get("/logs", headers=AUTH).status_code == 404
    path.write_text("two\n")
    assert client.get("/logs", headers=AUTH).json()["lines"] == ["two"]


def test_rotated_file_is_read_fresh_each_request(tmp_path):
    path = tmp_path / "bot.log"
    path.write_text("old\n")
    client = TestClient(create_app(tmp_path / "state.json", token=TOKEN, log_file=path))
    assert client.get("/logs", headers=AUTH).json()["lines"] == ["old"]
    path.rename(tmp_path / "bot.log.1")
    path.write_text("new\n")
    assert client.get("/logs", headers=AUTH).json()["lines"] == ["new"]


def assert_consecutive(body):
    complete = body["lines"][:-1] if body.get("partial") else body["lines"]
    assert all(line.startswith("line ") for line in complete)
    numbers = [int(line.split()[1]) for line in complete]
    assert numbers == list(range(numbers[0], numbers[0] + len(complete)))
    if body.get("partial"):
        assert f"line {numbers[-1] + 1}".startswith(body["lines"][-1])


@pytest.mark.parametrize("half", ["l", "line ", "line 133", "line 1339", "line 1339\r"])
def test_half_written_last_line_is_returned_and_flagged(tmp_path, half):
    path = tmp_path / "bot.log"
    path.write_bytes(("".join(f"line {i}\n" for i in range(1339)) + half).encode())
    body = get(tmp_path, path, "?lines=50").json()
    assert body["partial"] is True
    assert len(body["lines"]) == 50
    assert body["lines"][-1] == half.rstrip("\r")
    assert_consecutive(body)
    with path.open("a") as handle:
        handle.write("line 1339\n"[len(half.rstrip("\r")) :])
    body = get(tmp_path, path, "?lines=50").json()
    assert "partial" not in body
    assert body["lines"][-1] == "line 1339"
    assert_consecutive(body)


def test_concurrent_appends_do_not_break_reads(tmp_path):
    path = tmp_path / "bot.log"
    path.write_text("".join(f"line {i}\n" for i in range(1000)))
    stop = threading.Event()

    def writer():
        i = 1000
        with path.open("a") as handle:
            while not stop.is_set():
                handle.write(f"line {i}\n")
                handle.flush()
                i += 1

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        client = TestClient(create_app(tmp_path / "state.json", token=TOKEN, log_file=path))
        for _ in range(20):
            body = client.get("/logs?lines=50", headers=AUTH).json()
            assert len(body["lines"]) == 50
            assert_consecutive(body)
    finally:
        stop.set()
        thread.join()


def test_crlf_and_utf8_split_across_block_boundary(tmp_path):
    path = tmp_path / "bot.log"
    prefix = b"a" * (logs.BLOCK_BYTES - 1)
    path.write_bytes(prefix + "ż\r\n".encode() + b"tail\r\n")
    lines, truncated, _ = logs.read_tail(path, 2)
    assert lines == ["a" * (logs.BLOCK_BYTES - 1) + "ż", "tail"]
    assert truncated is False


def test_many_long_lines_over_cap_are_whole_and_flagged(tmp_path):
    path = tmp_path / "bot.log"
    line = b"L" * 4095
    path.write_bytes(b"".join(b"%04d" % i + line + b"\n" for i in range(2000)))
    body = get(tmp_path, path, "?lines=2000").json()
    assert body["truncated"] is True
    assert 0 < len(body["lines"]) < 2000
    assert all(len(text) == 4099 for text in body["lines"])
    assert body["lines"][-1].startswith("1999")


def test_exactly_requested_lines_at_block_boundary(tmp_path):
    path = tmp_path / "bot.log"
    row = b"r" * 1023 + b"\n"
    path.write_bytes(row * 64 * 3)
    lines, truncated, _ = logs.read_tail(path, 64)
    assert lines == ["r" * 1023] * 64
    assert truncated is False


def test_logs_endpoint_sends_no_command_to_the_bot(tmp_path, monkeypatch):
    from mlc.agent import bot_socket

    sent = []
    monkeypatch.setattr(bot_socket.BotSocket, "send", lambda self, *a, **k: sent.append(a))
    path = tmp_path / "bot.log"
    path.write_text("x\n")
    assert get(tmp_path, path).status_code == 200
    assert sent == []
