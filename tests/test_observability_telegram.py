import hashlib
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
TEMPLATE = REPO / "infra" / "observability" / "alertmanager.yml"
RENDER = REPO / "scripts" / "observability" / "render-alertmanager.py"
AM_VERSION = "0.35.1"
AM_TARBALL = f"alertmanager-{AM_VERSION}.linux-amd64.tar.gz"
AM_SHA256 = "626bb9ae4486e14044705a6d6a0394f2ad8e3bf40df918f18f15b3d3775aa069"
AM_URL = f"https://github.com/prometheus/alertmanager/releases/download/v{AM_VERSION}/{AM_TARBALL}"
CHAT_ID = "-1001234567"
BOT_TOKEN = "424242:fake-token-for-the-local-endpoint"  # noqa: S105 - token of the local fake endpoint
TOKEN_SHAPE = re.compile(r"(?<![0-9])[0-9]{8,10}:[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])")


def render(out: Path, **env: str) -> subprocess.CompletedProcess:
    base = {k: v for k, v in os.environ.items() if not k.startswith("MLC_TELEGRAM")}
    return subprocess.run(  # noqa: S603 - fixed script path from the repo
        [sys.executable, str(RENDER), "--out", str(out)],
        env=base | env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def secrets_dir(tmp_path: Path) -> tuple[Path, Path]:
    token = tmp_path / "secrets" / "telegram_bot_token"
    token.parent.mkdir()
    token.write_text(BOT_TOKEN + "\n")
    return token, tmp_path / "out" / "alertmanager.yml"


@pytest.fixture(scope="session")
def alertmanager_bin() -> Path:
    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "mlc-alertmanager"
    target = cache / AM_VERSION
    if not (target / "alertmanager").exists():
        cache.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(dir=cache))
        try:
            tarball = work / AM_TARBALL
            for attempt in range(5):
                try:
                    urllib.request.urlretrieve(AM_URL, tarball)  # noqa: S310 - pinned https release URL
                    break
                except OSError:
                    if attempt == 4:
                        raise
                    time.sleep(3)
            assert hashlib.sha256(tarball.read_bytes()).hexdigest() == AM_SHA256
            with tarfile.open(tarball) as tar:
                tar.extractall(work, filter="data")
            unpacked = work / AM_TARBALL.removesuffix(".tar.gz")
            try:
                unpacked.rename(target)
            except OSError:
                if not (target / "alertmanager").exists():
                    raise
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return target


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextmanager
def fake_telegram(status: int = 200):
    messages: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.headers.get("Content-Type", "").startswith("application/json"):
                fields = json.loads(body or b"{}")
            else:
                from urllib.parse import parse_qsl

                fields = dict(parse_qsl(body.decode()))
            if self.path.endswith("/sendMessage"):
                messages.append({"path": self.path, **fields})
            reply = {
                "ok": status == 200,
                "description": "Bad Request: chat not found",
                "result": {"message_id": len(messages), "date": 0, "chat": {"id": int(CHAT_ID)}},
            }
            data = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", messages
    finally:
        server.shutdown()
        server.server_close()


def api(port: int, path: str, body=None):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="GET" if body is None else "POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310 - local Alertmanager
        raw = resp.read()
    return json.loads(raw) if raw else None


def wait_for(what: str, check, timeout: float = 30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.2)
    raise AssertionError(f"timed out waiting for {what}")


@contextmanager
def running_alertmanager(binary: Path, config: Path, storage: Path):
    port = free_port()
    log = storage.parent / "alertmanager.log"
    with log.open("w") as out:
        proc = subprocess.Popen(  # noqa: S603 - pinned Alertmanager binary
            [
                str(binary / "alertmanager"),
                f"--config.file={config}",
                f"--storage.path={storage}",
                f"--web.listen-address=127.0.0.1:{port}",
                "--cluster.listen-address=",
            ],
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    try:

        def ready():
            assert proc.poll() is None, log.read_text()[-2000:]
            try:
                return (
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/-/ready", timeout=1).status
                    == 200
                )  # noqa: S310
            except OSError:
                return False

        wait_for("Alertmanager ready", ready)
        yield port, log
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def alert(name: str, host: str, severity: str, ends: datetime | None = None) -> dict:
    now = datetime.now(UTC)
    body = {
        "labels": {"alertname": name, "host": host, "severity": severity},
        "startsAt": (now - timedelta(minutes=1)).isoformat(),
    }
    if ends:
        body["endsAt"] = ends.isoformat()
    return body


def tracked_files() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "-z"],  # noqa: S607 - git on PATH
        cwd=REPO,
        capture_output=True,
        check=True,
    ).stdout
    return [REPO / name for name in out.decode().split("\0") if name]


def token_hits(paths: list[Path]) -> list[str]:
    hits = []
    for path in paths:
        if not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8", errors="ignore")
        hits += [
            f"{path.relative_to(REPO) if path.is_relative_to(REPO) else path}"
            for _ in TOKEN_SHAPE.finditer(text)
        ]
    return hits


def test_template_routes_critical_and_warning_to_telegram_grouped_by_host():
    config = yaml.safe_load(TEMPLATE.read_text())
    route = config["route"]
    assert route["group_by"] == ["host"]
    assert route["repeat_interval"] == "4h"
    assert route["receiver"] == "drop"
    [sub] = route["routes"]
    assert sub["receiver"] == "telegram"
    assert sub["matchers"] == ['severity=~"critical|warning"']
    receivers = {r["name"]: r for r in config["receivers"]}
    assert set(receivers["drop"]) == {"name"}
    [tg] = receivers["telegram"]["telegram_configs"]
    assert tg["send_resolved"] is True
    assert tg["bot_token_file"].startswith("/etc/")
    assert "bot_token" not in tg
    assert tg["chat_id"] == "${MLC_TELEGRAM_CHAT_ID}"


def test_render_fills_chat_id_and_never_writes_the_token(tmp_path):
    token, out = secrets_dir(tmp_path)
    result = render(out, MLC_TELEGRAM_CHAT_ID=CHAT_ID, MLC_TELEGRAM_BOT_TOKEN_FILE=str(token))
    assert result.returncode == 0, result.stderr
    text = out.read_text()
    assert BOT_TOKEN not in text + result.stdout + result.stderr
    [tg] = yaml.safe_load(text)["receivers"][1]["telegram_configs"]
    assert tg["chat_id"] == int(CHAT_ID)
    assert tg["bot_token_file"] == str(token)
    assert tg["api_url"] == "https://api.telegram.org"
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_render_keeps_the_default_token_path_outside_the_repo(tmp_path):
    out = tmp_path / "alertmanager.yml"
    assert render(out, MLC_TELEGRAM_CHAT_ID="42").returncode == 0
    [tg] = yaml.safe_load(out.read_text())["receivers"][1]["telegram_configs"]
    assert tg["bot_token_file"] == "/etc/alertmanager/telegram_bot_token"  # noqa: S105 - a path, not a secret


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "MLC_TELEGRAM_CHAT_ID"),
        ({"MLC_TELEGRAM_CHAT_ID": ""}, "MLC_TELEGRAM_CHAT_ID"),
        ({"MLC_TELEGRAM_CHAT_ID": "0"}, "MLC_TELEGRAM_CHAT_ID"),
        ({"MLC_TELEGRAM_CHAT_ID": "12ab"}, "MLC_TELEGRAM_CHAT_ID"),
        ({"MLC_TELEGRAM_CHAT_ID": "1e9"}, "MLC_TELEGRAM_CHAT_ID"),
        ({"MLC_TELEGRAM_CHAT_ID": "12\nx: 1"}, "MLC_TELEGRAM_CHAT_ID"),
        ({"MLC_TELEGRAM_CHAT_ID": "42", "MLC_TELEGRAM_BOT_TOKEN_FILE": "token"}, "absolute"),
        (
            {"MLC_TELEGRAM_CHAT_ID": "42", "MLC_TELEGRAM_BOT_TOKEN_FILE": str(REPO / "token")},
            "outside the repository",
        ),
        (
            {"MLC_TELEGRAM_CHAT_ID": "42", "MLC_TELEGRAM_API": "file:///etc/passwd"},
            "MLC_TELEGRAM_API",
        ),
    ],
)
def test_render_refuses_bad_input_and_writes_nothing(tmp_path, env, message):
    out = tmp_path / "alertmanager.yml"
    result = render(out, **env)
    assert result.returncode == 2
    assert message in result.stderr
    assert not out.exists()


def test_render_refuses_an_output_inside_the_repo():
    out = REPO / "alertmanager.rendered.yml"
    result = render(out, MLC_TELEGRAM_CHAT_ID="42")
    assert result.returncode == 2
    assert "--out must be outside the repository" in result.stderr
    assert not out.exists()


def inline_token_template() -> str:
    template = yaml.safe_load(TEMPLATE.read_text())
    template["receivers"][1]["telegram_configs"][0]["bot_token"] = "x"  # noqa: S105 - fake inline token the renderer must refuse
    return yaml.safe_dump(template)


@pytest.mark.parametrize(
    ("template", "message"),
    [
        (inline_token_template(), "bot_token_file"),
        ("- a\n- b\n", "YAML mapping"),
        ("receivers: [1, {name: x, telegram_configs: [2]}]\n", "no telegram_configs"),
        ("route: [unclosed\n", "not valid YAML"),
        (TEMPLATE.read_text().replace("${MLC_TELEGRAM_CHAT_ID}", "42"), "chat_id must be"),
        (None, "cannot read template"),
        (
            TEMPLATE.read_text().replace(
                "/etc/alertmanager/telegram_bot_token", "secrets/telegram_bot_token"
            ),
            "bot_token_file must be an absolute path",
        ),
        (
            TEMPLATE.read_text().replace(
                "bot_token_file: /etc/alertmanager/telegram_bot_token", "send_resolved: true"
            ),
            "bot_token_file must be an absolute path",
        ),
    ],
)
def test_render_refuses_a_bad_template_and_writes_nothing(tmp_path, template, message):
    bad = tmp_path / "bad.yml"
    if template is not None:
        bad.write_text(template)
    out = tmp_path / "out.yml"
    result = subprocess.run(  # noqa: S603 - fixed script path from the repo
        [sys.executable, str(RENDER), "--out", str(out), "--template", str(bad)],
        env=os.environ | {"MLC_TELEGRAM_CHAT_ID": "42"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 2
    assert message in result.stderr
    assert "Traceback" not in result.stderr
    assert not out.exists()


def test_amtool_accepts_the_rendered_example_and_rejects_the_raw_template(
    tmp_path, alertmanager_bin
):
    token, out = secrets_dir(tmp_path)
    assert (
        render(out, MLC_TELEGRAM_CHAT_ID=CHAT_ID, MLC_TELEGRAM_BOT_TOKEN_FILE=str(token)).returncode
        == 0
    )
    amtool = str(alertmanager_bin / "amtool")
    ok = subprocess.run(  # noqa: S603 - pinned amtool binary
        [amtool, "check-config", str(out)], capture_output=True, text=True, timeout=30
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "SUCCESS" in ok.stdout
    assert BOT_TOKEN not in ok.stdout + ok.stderr
    raw = subprocess.run(  # noqa: S603 - pinned amtool binary
        [amtool, "check-config", str(TEMPLATE)], capture_output=True, text=True, timeout=30
    )
    assert raw.returncode != 0


def test_alertmanager_sends_one_message_per_firing_alert_one_on_resolve_none_silenced(
    tmp_path, alertmanager_bin
):
    token, out = secrets_dir(tmp_path)
    with fake_telegram() as (telegram_url, messages):
        result = render(
            out,
            MLC_TELEGRAM_CHAT_ID=CHAT_ID,
            MLC_TELEGRAM_BOT_TOKEN_FILE=str(token),
            MLC_TELEGRAM_API=telegram_url,
        )
        assert result.returncode == 0, result.stderr
        config = yaml.safe_load(out.read_text())
        config["route"] |= {"group_wait": "1s", "group_interval": "1s"}
        out.write_text(yaml.safe_dump(config, sort_keys=False, width=1000))
        storage = tmp_path / "data"
        storage.mkdir()
        with running_alertmanager(alertmanager_bin, out, storage) as (port, log):
            now = datetime.now(UTC)
            api(
                port,
                "/api/v2/silences",
                {
                    "matchers": [
                        {"name": "alertname", "value": "Muted", "isRegex": False, "isEqual": True}
                    ],
                    "startsAt": now.isoformat(),
                    "endsAt": (now + timedelta(hours=1)).isoformat(),
                    "createdBy": "test",
                    "comment": "silenced alert must not reach Telegram",
                },
            )
            api(
                port,
                "/api/v2/alerts",
                [
                    alert("BotDown", "worker-1", "critical"),
                    alert("DiskFull", "worker-2", "warning"),
                    alert("Muted", "worker-3", "critical"),
                    alert("Chatty", "worker-4", "info"),
                ],
            )
            wait_for("two firing messages", lambda: len(messages) >= 2)
            time.sleep(4)
            assert len(messages) == 2, (messages, log.read_text()[-2000:])
            texts = sorted(m["text"] for m in messages)
            assert texts == [
                "FIRING worker-1: BotDown (critical)",
                "FIRING worker-2: DiskFull (warning)",
            ]
            for m in messages:
                assert m["path"] == f"/bot{BOT_TOKEN}/sendMessage"
                assert str(m["chat_id"]) == CHAT_ID

            api(
                port,
                "/api/v2/alerts",
                [alert("BotDown", "worker-1", "critical", ends=datetime.now(UTC))],
            )
            wait_for("the resolved message", lambda: len(messages) >= 3)
            time.sleep(4)
            assert len(messages) == 3, messages
            assert messages[2]["text"] == "RESOLVED worker-1: BotDown (critical)"
            assert all(
                "worker-3" not in m["text"] and "worker-4" not in m["text"] for m in messages
            )
            assert BOT_TOKEN not in log.read_text()


def assert_no_token(text: str) -> None:
    secret = BOT_TOKEN.split(":", 1)[1]
    forms = [BOT_TOKEN, secret, BOT_TOKEN.replace(":", "%3a"), BOT_TOKEN.replace(":", "%3A")]
    assert [form for form in forms if form in text] == [], text[-2000:]


@pytest.mark.parametrize("failure", ["http-400", "connection-refused"])
def test_a_failing_telegram_never_puts_the_token_in_the_log(tmp_path, alertmanager_bin, failure):
    token, out = secrets_dir(tmp_path)
    with fake_telegram(status=400) as (telegram_url, messages):
        if failure == "connection-refused":
            telegram_url = f"http://127.0.0.1:{free_port()}"
        env = {
            "MLC_TELEGRAM_CHAT_ID": CHAT_ID,
            "MLC_TELEGRAM_BOT_TOKEN_FILE": str(token),
            "MLC_TELEGRAM_API": telegram_url,
        }
        assert render(out, **env).returncode == 0
        config = yaml.safe_load(out.read_text())
        config["route"] |= {"group_wait": "1s", "group_interval": "1s"}
        out.write_text(yaml.safe_dump(config, sort_keys=False, width=1000))
        storage = tmp_path / "data"
        storage.mkdir()
        with running_alertmanager(alertmanager_bin, out, storage) as (port, log):
            api(port, "/api/v2/alerts", [alert("BotDown", "worker-1", "critical")])
            wait_for(
                "a failed notify in the log", lambda: "Notify attempt failed" in log.read_text()
            )
            text = log.read_text()
    assert messages if failure == "http-400" else not messages
    assert_no_token(text)


def test_alertmanager_listens_only_on_loopback(tmp_path, alertmanager_bin):
    token, out = secrets_dir(tmp_path)
    assert (
        render(out, MLC_TELEGRAM_CHAT_ID=CHAT_ID, MLC_TELEGRAM_BOT_TOKEN_FILE=str(token)).returncode
        == 0
    )
    storage = tmp_path / "data"
    storage.mkdir()
    with running_alertmanager(alertmanager_bin, out, storage) as (port, log):
        text = log.read_text()
        assert f"127.0.0.1:{port}" in text
        assert "0.0.0.0" not in text  # noqa: S104 - asserting it is absent
        assert ":9094" not in text


def test_no_telegram_token_shaped_string_in_the_repo():
    assert token_hits(tracked_files()) == []


def test_token_scan_catches_a_planted_token(tmp_path):
    planted = tmp_path / "leak.env"
    planted.write_text("TOKEN=" + "1234567890" + ":" + "A" * 20 + "b_c-" + "Z" * 11 + "\n")
    harmless = tmp_path / "ok.txt"
    harmless.write_text(BOT_TOKEN + " 12345678901:" + "A" * 35 + "\n")
    assert len(token_hits([planted])) == 1
    assert token_hits([harmless]) == []
