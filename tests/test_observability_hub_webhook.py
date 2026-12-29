import hashlib
import json
import os
import re
import shutil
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
from own_port import closed_port, start_on_own_port

REPO = Path(__file__).resolve().parents[1]
TEMPLATE = REPO / "infra" / "observability" / "alertmanager.yml"
RENDER = REPO / "scripts" / "observability" / "render-alertmanager.py"
AM_VERSION = "0.28.1"
AM_TARBALL = f"alertmanager-{AM_VERSION}.linux-amd64.tar.gz"
AM_SHA256 = "5ac7ab5e4b8ee5ce4d8fb0988f9cb275efcc3f181b4b408179fafee121693311"
AM_URL = f"https://github.com/prometheus/alertmanager/releases/download/v{AM_VERSION}/{AM_TARBALL}"
HUB_URL = "http://127.0.0.1:8090"
SECRET = "fake-hub-secret-for-the-local-endpoint"  # noqa: S105 - secret of the local fake endpoint
TOKEN_SHAPE = re.compile(r"(?<![0-9])[0-9]{8,10}:[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])")


def render(out: Path, **env: str) -> subprocess.CompletedProcess:
    base = {
        k: v for k, v in os.environ.items() if not k.startswith(("MLC_HUB", "MLC_ALERTMANAGER"))
    }
    return subprocess.run(  # noqa: S603 - fixed script path from the repo
        [sys.executable, str(RENDER), "--out", str(out)],
        env=base | env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def secrets_dir(tmp_path: Path) -> tuple[Path, Path]:
    secret = tmp_path / "secrets" / "hub_alert_secret"
    secret.parent.mkdir()
    secret.write_text(SECRET + "\n")
    return secret, tmp_path / "out" / "alertmanager.yml"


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


@contextmanager
def fake_hub(status: int = 200, location: str | None = None):
    messages: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            messages.append({"path": self.path, "auth": self.headers.get("Authorization"), **body})
            self.send_response(status)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            messages.append({"path": self.path, "auth": self.headers.get("Authorization")})
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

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


def said(message: dict) -> list[tuple[str, str, str, str]]:
    return sorted(
        (a["status"], a["labels"]["host"], a["labels"]["alertname"], a["labels"]["severity"])
        for a in message["alerts"]
    )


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
    log = storage.parent / "alertmanager.log"

    def launch(port):
        with log.open("w") as out:
            return subprocess.Popen(  # noqa: S603 - pinned Alertmanager binary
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

    proc, port = start_on_own_port(launch, log)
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


def phone_webhook(text: str) -> dict:
    receivers = {r["name"]: r for r in yaml.safe_load(text)["receivers"]}
    [webhook] = receivers["phone"]["webhook_configs"]
    return webhook


def test_template_routes_critical_and_warning_to_the_phone_grouped_by_host():
    config = yaml.safe_load(TEMPLATE.read_text())
    route = config["route"]
    assert route["group_by"] == ["host"]
    assert route["repeat_interval"] == "4h"
    assert route["receiver"] == "drop"
    [sub] = route["routes"]
    assert sub["receiver"] == "phone"
    assert sub["matchers"] == ['severity=~"critical|warning"']
    receivers = {r["name"]: r for r in config["receivers"]}
    assert set(receivers) == {"drop", "phone"}
    assert set(receivers["drop"]) == {"name"}
    assert set(receivers["phone"]) == {"name", "webhook_configs"}
    webhook = phone_webhook(TEMPLATE.read_text())
    assert webhook["send_resolved"] is True
    assert webhook["url"] == "${MLC_HUB_URL}/api/alertmanager"
    assert webhook["http_config"] == {
        "follow_redirects": False,
        "authorization": {"credentials_file": "/run/secrets/hub_alert_secret"},
    }


def test_the_tests_run_the_alertmanager_version_that_ships():
    compose = yaml.safe_load((TEMPLATE.parent / "compose.yml").read_text())
    assert f":v{AM_VERSION}@" in compose["services"]["alertmanager"]["image"] + "@"


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirecting_hub_never_sends_the_secret_to_another_host(
    alertmanager_bin, tmp_path, status
):
    secret, out = secrets_dir(tmp_path)
    with (
        fake_hub() as (other, leaked),
        fake_hub(status, location=other.replace("127.0.0.1", "localhost") + "/x") as (hub, got),
    ):
        env = {"MLC_HUB_URL": hub, "MLC_ALERTMANAGER_HUB_SECRET_FILE": str(secret)}
        assert render(out, **env).returncode == 0
        config = yaml.safe_load(out.read_text())
        config["route"] |= {"group_wait": "1s", "group_interval": "1s"}
        out.write_text(yaml.safe_dump(config))
        with running_alertmanager(alertmanager_bin, out, tmp_path / "data") as (port, log):
            api(port, "/api/v2/alerts", [alert("MlcNoBot", "worker-a", "critical")])
            wait_for(
                "a leak or a refused delivery",
                lambda: leaked or re.search(r"Notify (attempt|for alerts) failed", log.read_text()),
            )
    assert got[0]["auth"] == f"Bearer {SECRET}"
    assert leaked == []


@pytest.mark.parametrize("hub_url", [HUB_URL, HUB_URL + "/"])
def test_render_fills_the_hub_url_and_never_writes_the_secret(tmp_path, hub_url):
    secret, out = secrets_dir(tmp_path)
    result = render(out, MLC_HUB_URL=hub_url, MLC_ALERTMANAGER_HUB_SECRET_FILE=str(secret))
    assert result.returncode == 0, result.stderr
    text = out.read_text()
    assert SECRET not in text + result.stdout + result.stderr
    webhook = phone_webhook(text)
    assert webhook["url"] == f"{HUB_URL}/api/alertmanager"
    assert webhook["http_config"]["authorization"] == {"credentials_file": str(secret)}
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


@pytest.mark.parametrize("url", ["http://hub-relay:8788", "https://hub.example"])
def test_render_accepts_the_relay_over_http_and_any_host_over_https(tmp_path, url):
    out = tmp_path / "alertmanager.yml"
    assert render(out, MLC_HUB_URL=url).returncode == 0
    assert phone_webhook(out.read_text())["url"] == f"{url}/api/alertmanager"


def test_render_keeps_the_default_secret_path_outside_the_repo(tmp_path):
    out = tmp_path / "alertmanager.yml"
    assert render(out, MLC_HUB_URL=HUB_URL).returncode == 0
    authorization = phone_webhook(out.read_text())["http_config"]["authorization"]
    assert authorization["credentials_file"] == "/run/secrets/hub_alert_secret"


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "MLC_HUB_URL"),
        *(
            ({"MLC_HUB_URL": url}, "MLC_HUB_URL")
            for url in (
                "",
                "127.0.0.1:8090",
                "file:///etc/passwd",
                "http://",
                "http://127.0.0.1:0",
                "http://127.0.0.1:abc",
                "http://127.0.0.1:99999",
                "http://user:pass@127.0.0.1:8090",
                "http://127.0.0.1:8090?x=1",
                "http://127.0.0.1:8090#x",
                "http://127.0.0.1:8090?",
                "http://127.0.0.1:8090#",
                "http://hub.example:8788",
                "http://hub-relay.example:8788",
                "http://127.0.0.1:8090\nx: 1",
            )
        ),
        (
            {"MLC_HUB_URL": HUB_URL, "MLC_ALERTMANAGER_HUB_SECRET_FILE": "secret"},
            "absolute",
        ),
        (
            {"MLC_HUB_URL": HUB_URL, "MLC_ALERTMANAGER_HUB_SECRET_FILE": str(REPO / "secret")},
            "outside the repository",
        ),
    ],
)
def test_render_refuses_bad_input_and_writes_nothing(tmp_path, env, message):
    out = tmp_path / "alertmanager.yml"
    result = render(out, **env)
    assert result.returncode == 2
    assert message in result.stderr
    assert "Traceback" not in result.stderr
    assert "user:pass" not in result.stderr
    assert not out.exists()


def test_render_refuses_an_output_inside_the_repo():
    out = REPO / "alertmanager.rendered.yml"
    result = render(out, MLC_HUB_URL=HUB_URL)
    assert result.returncode == 2
    assert "--out must be outside the repository" in result.stderr
    assert not out.exists()


def inline_secret_template() -> str:
    template = yaml.safe_load(TEMPLATE.read_text())
    webhook = template["receivers"][1]["webhook_configs"][0]
    webhook["http_config"]["authorization"]["credentials"] = "x"
    return yaml.safe_dump(template)


@pytest.mark.parametrize(
    ("template", "message"),
    [
        (inline_secret_template(), "inline secret"),
        ("- a\n- b\n", "YAML mapping"),
        ("receivers: [1, {name: x, webhook_configs: [2]}]\n", "no webhook_configs"),
        ("route: [unclosed\n", "not valid YAML"),
        (TEMPLATE.read_text().replace("${MLC_HUB_URL}", "http://x"), "url must be"),
        (None, "cannot read template"),
        (
            TEMPLATE.read_text().replace("/run/secrets/hub_alert_secret", "secrets/hub"),
            "credentials_file must be an absolute path",
        ),
        (
            TEMPLATE.read_text().replace(
                "credentials_file: /run/secrets/hub_alert_secret", "type: Bearer"
            ),
            "credentials_file must be an absolute path",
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
        env=os.environ | {"MLC_HUB_URL": HUB_URL},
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
    secret, out = secrets_dir(tmp_path)
    assert (
        render(out, MLC_HUB_URL=HUB_URL, MLC_ALERTMANAGER_HUB_SECRET_FILE=str(secret)).returncode
        == 0
    )
    amtool = str(alertmanager_bin / "amtool")
    ok = subprocess.run(  # noqa: S603 - pinned amtool binary
        [amtool, "check-config", str(out)], capture_output=True, text=True, timeout=30
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "SUCCESS" in ok.stdout
    assert SECRET not in ok.stdout + ok.stderr
    raw = subprocess.run(  # noqa: S603 - pinned amtool binary
        [amtool, "check-config", str(TEMPLATE)], capture_output=True, text=True, timeout=30
    )
    assert raw.returncode != 0


def test_alertmanager_sends_one_message_per_firing_alert_one_on_resolve_none_silenced(
    tmp_path, alertmanager_bin
):
    secret, out = secrets_dir(tmp_path)
    with fake_hub() as (hub_url, messages):
        result = render(
            out,
            MLC_HUB_URL=hub_url,
            MLC_ALERTMANAGER_HUB_SECRET_FILE=str(secret),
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
                    "comment": "silenced alert must not reach the hub",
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
            assert sorted(said(m) for m in messages) == [
                [("firing", "worker-1", "BotDown", "critical")],
                [("firing", "worker-2", "DiskFull", "warning")],
            ]

            api(
                port,
                "/api/v2/alerts",
                [alert("BotDown", "worker-1", "critical", ends=datetime.now(UTC))],
            )
            wait_for("the resolved message", lambda: len(messages) >= 3)
            time.sleep(4)
            assert len(messages) == 3, messages
            assert said(messages[2]) == [("resolved", "worker-1", "BotDown", "critical")]
            for m in messages:
                assert m["path"] == "/api/alertmanager"
                assert m["auth"] == f"Bearer {SECRET}"
            assert SECRET not in log.read_text()


@pytest.mark.parametrize("failure", ["http-400", "http-503", "connection-refused"])
def test_a_failing_hub_never_puts_the_secret_in_the_log(tmp_path, alertmanager_bin, failure):
    secret, out = secrets_dir(tmp_path)
    with (
        closed_port() as dead,
        fake_hub(status=400 if failure == "http-400" else 503) as (hub_url, messages),
    ):
        if failure == "connection-refused":
            hub_url = f"http://127.0.0.1:{dead}"
        env = {
            "MLC_HUB_URL": hub_url,
            "MLC_ALERTMANAGER_HUB_SECRET_FILE": str(secret),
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
                "a failed notify in the log",
                lambda: re.search("Notify (attempt|for alerts) failed", log.read_text()),
            )
            text = log.read_text()
    assert bool(messages) == failure.startswith("http")
    assert SECRET not in text


def test_alertmanager_listens_only_on_loopback(tmp_path, alertmanager_bin):
    secret, out = secrets_dir(tmp_path)
    assert (
        render(out, MLC_HUB_URL=HUB_URL, MLC_ALERTMANAGER_HUB_SECRET_FILE=str(secret)).returncode
        == 0
    )
    storage = tmp_path / "data"
    storage.mkdir()
    with running_alertmanager(alertmanager_bin, out, storage) as (port, log):
        text = log.read_text()
        assert f"127.0.0.1:{port}" in text
        assert "0.0.0.0" not in text  # noqa: S104 - asserting it is absent
        assert ":9094" not in text


def test_no_chat_bot_token_shaped_string_in_the_repo():
    assert token_hits(tracked_files()) == []


def test_token_scan_catches_a_planted_token(tmp_path):
    planted = tmp_path / "leak.env"
    planted.write_text("TOKEN=" + "1234567890" + ":" + "A" * 20 + "b_c-" + "Z" * 11 + "\n")
    harmless = tmp_path / "ok.txt"
    harmless.write_text("424242:fake-token 12345678901:" + "A" * 35 + "\n")
    assert len(token_hits([planted])) == 1
    assert token_hits([harmless]) == []
