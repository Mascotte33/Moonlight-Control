from __future__ import annotations

import os
import re
import secrets
import shutil
import socketserver
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
COMPOSE = REPO / "infra" / "observability" / "compose.yml"
RENDER = REPO / "scripts" / "observability" / "render-alertmanager.py"
OTHER_CHANNEL = re.compile("telegram|discord|slack|ntfy", re.IGNORECASE)
PORT_FREE = "services:\n  alertmanager:\n    ports: !reset []\n"


class UnixHttpServer(ThreadingHTTPServer):
    address_family = socketserver.socket.AF_UNIX

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "hub", 0


def recorder(seen: list[tuple[str, str | None]], reply: dict[str, object]) -> type:
    class Handler(BaseHTTPRequestHandler):
        def answer(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.path, self.headers.get("Authorization")))
            self.send_response(int(reply["status"]))
            if reply.get("location"):
                self.send_header("Location", str(reply["location"]))
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_POST = answer

        def address_string(self) -> str:
            return "test"

        def log_message(self, *args: object) -> None:
            pass

    return Handler


def serve(server: ThreadingHTTPServer) -> ThreadingHTTPServer:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class Stack:
    def __init__(self, work: Path) -> None:
        self.secret = secrets.token_urlsafe(32)
        self.project = f"ft360-{secrets.token_hex(4)}"
        self.hub_seen: list[tuple[str, str | None]] = []
        self.other_seen: list[tuple[str, str | None]] = []
        self.hub_reply: dict[str, object] = {"status": 200}
        self.work = work
        self.servers: list[ThreadingHTTPServer] = []
        clean = {k: v for k, v in os.environ.items() if not k.startswith("MLC_")}
        self.env = clean | {
            "MLC_HUB_URL": "http://hub-relay:8788",
            "MLC_OBS_GRAFANA_PASSWORD_FILE": str(work / "unused"),
            "MLC_OBS_AGENT_TOKEN_FILE": str(work / "unused"),
            "MLC_OBS_ALERTMANAGER_CONFIG": str(work / "alertmanager.yml"),
            "MLC_OBS_HUB_ALERT_SECRET_FILE": str(work / "secret"),
            "MLC_OBS_HUB_SOCKET_DIR": str(work / "socket"),
        }

    def run(self, *argv: str) -> str:
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell
            argv, env=self.env, capture_output=True, text=True, check=False
        )
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    def compose(self, *args: str) -> str:
        files = ("-f", str(COMPOSE), "-f", str(self.work / "override.yml"))
        return self.run("docker", "compose", "-p", self.project, *files, *args)

    def start(self) -> None:
        (self.work / "unused").touch()
        (self.work / "override.yml").write_text(PORT_FREE)
        (self.work / "secret").write_text(self.secret)
        (self.work / "secret").chmod(0o644)
        config = self.work / "alertmanager.yml"
        self.run(sys.executable, str(RENDER), "--out", str(config))
        config.write_text(
            re.sub(r"(group_wait|group_interval): \S+", r"\1: 1s", config.read_text())
        )
        config.chmod(0o644)
        (self.work / "socket").mkdir()
        (self.work / "socket").chmod(0o755)
        path = self.work / "socket" / "hub.sock"
        hub = UnixHttpServer(str(path), recorder(self.hub_seen, self.hub_reply))
        path.chmod(0o666)
        self.servers.append(serve(hub))
        self.compose("up", "-d", "--wait", "alertmanager", "hub-relay")
        gateway = self.run(
            "docker",
            "network",
            "inspect",
            f"{self.project}_default",
            "--format",
            "{{(index .IPAM.Config 0).Gateway}}",
        ).strip()
        other = ThreadingHTTPServer((gateway, 0), recorder(self.other_seen, {"status": 200}))
        self.servers.append(serve(other))
        self.other_url = f"http://{gateway}:{other.server_port}"

    def fire(self, host: str) -> None:
        labels = ("alertname=MlcNoBot", f"host={host}", "severity=critical")
        url = "--alertmanager.url=http://127.0.0.1:9093"
        self.compose("exec", "-T", "alertmanager", "amtool", "alert", "add", *labels, url)

    def stop(self) -> None:
        try:
            self.compose("down", "-v", "-t", "2")
        finally:
            for server in self.servers:
                server.shutdown()
                server.server_close()


def wait_for(condition, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.1)
    return False


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    if shutil.which("docker") is None:
        pytest.skip("docker is not installed")
    running = Stack(tmp_path_factory.mktemp("phone-only"))
    try:
        running.start()
        yield running
    finally:
        running.stop()


def tracked_files(repo: Path) -> list[Path]:
    folders = ("docs/plan.md", "src", "infra", "scripts", "verify")
    out = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["git", "ls-files", "-z", *folders],  # noqa: S607 - git on PATH
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [repo / name for name in out.split("\0") if (repo / name).is_file()]


def other_channel_mentions(repo: Path) -> list[str]:
    return [
        path.relative_to(repo).as_posix()
        for path in tracked_files(repo)
        if OTHER_CHANNEL.search(path.read_text(errors="ignore"))
    ]


def test_no_other_alert_channel_is_mentioned() -> None:
    assert REPO / "docs" / "plan.md" in tracked_files(REPO)
    assert other_channel_mentions(REPO) == []


def test_ignored_files_are_not_scanned_for_other_alert_channels(tmp_path) -> None:
    for name in ("infra/shipped.yml", "infra/.collections/vendored.yml"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("telegram")
    (tmp_path / ".gitignore").write_text(".collections/\n")
    for argv in (["git", "init", "-q"], ["git", "add", "."]):
        subprocess.run(argv, cwd=tmp_path, check=True)  # noqa: S603 - fixed argv, no shell
    assert other_channel_mentions(tmp_path) == ["infra/shipped.yml"]


def test_the_shipped_relay_carries_an_alert_and_its_secret_to_the_hub_socket(stack) -> None:
    stack.hub_reply.update(status=200, location=None)
    before = len(stack.hub_seen)
    stack.fire("relay")
    assert wait_for(lambda: len(stack.hub_seen) > before, 30)
    assert stack.hub_seen[before] == ("/api/alertmanager", f"Bearer {stack.secret}")


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_to_another_host_never_carries_the_hub_secret(stack, status) -> None:
    probe = f"{stack.other_url}/probe-{status}"
    stack.compose("exec", "-T", "alertmanager", "wget", "-q", "-O", "-", probe)
    assert (f"/probe-{status}", None) in stack.other_seen, "the other host must be reachable"
    path = f"/stolen-{status}"
    stack.hub_reply.update(status=status, location=stack.other_url + path)
    before = len(stack.hub_seen)
    stack.fire(f"redirect-{status}")
    assert wait_for(lambda: len(stack.hub_seen) > before, 30), "the redirect was never served"
    wait_for(lambda: any(seen == path for seen, _ in stack.other_seen), 3)
    leaked = [auth for seen, auth in stack.other_seen if seen == path and auth]
    assert not leaked, f"HTTP {status} sent the hub secret to {stack.other_url}"
