from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "ci" / "prometheus-scrape-check.py"
TOKEN = "s3cr3t" + "0123456789abcdef" * 3

FAKE_PROM = textwrap.dedent(
    """
    import json, sys, time
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from pathlib import Path

    port, mode, targets_dir = int(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    started = time.time()

    def entries():
        return json.loads((targets_dir / "agents.json").read_text())

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def reply(self, body):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            groups = entries()
            if self.path.startswith("/api/v1/status/runtimeinfo"):
                stamp = "2026-01-01T00:00:00Z"
                if mode == "reload" and len(groups) > 1:
                    stamp = "2026-01-01T00:05:00Z"
                return self.reply({"data": {"lastConfigTime": stamp}})
            if mode == "badjson":
                return self.reply(b"<html>not json")
            active = []
            for i, group in enumerate(groups):
                for t in group["targets"]:
                    added = i > 0
                    error = "server returned HTTP status 404 Not Found"
                    if added and mode == "unauthorized":
                        error = "server returned HTTP status 401 Unauthorized"
                    job = "other" if added and mode == "wrongjob" else "mlc-agent"
                    active.append({
                        "labels": {"instance": t, "job": job, **group.get("labels", {})},
                        "scrapeUrl": f"http://{t}/metrics",
                        "lastError": error,
                        "health": "down",
                    })
                    if added and mode == "duplicate":
                        active.append(dict(active[-1]))
            self.reply({"data": {"activeTargets": active}})

    HTTPServer(("127.0.0.1", port), H).serve_forever()
    """
)

FAKE_DOCKER = textwrap.dedent(
    """
    import os, signal, subprocess, sys
    from pathlib import Path

    state = Path(os.environ["FAKE_STATE"])
    args = sys.argv[1:]
    if args[:1] == ["run"] and "--entrypoint" in args:
        print("SUCCESS: config is valid")
        sys.exit(0)
    if args[:2] == ["run", "-d"]:
        port = next(a for a in args if a.startswith("--web.listen-address=")).rsplit(":", 1)[1]
        targets = next(a for a in args if a.endswith(":/etc/prometheus/targets:ro"))
        targets = targets.rsplit(":/etc/prometheus/targets:ro", 1)[0]
        proc = subprocess.Popen(
            [sys.executable, str(state / "fake_prom.py"), port, os.environ["FAKE_MODE"], targets],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        (state / "pid").write_text(str(proc.pid))
        (state / "argv").write_text("\\n".join(args))
        print("cid")
        sys.exit(0)
    if args[:1] == ["logs"]:
        print("fake prometheus log")
        sys.exit(0)
    if args[:2] == ["rm", "-f"]:
        pid = state / "pid"
        if pid.exists():
            os.killpg(int(pid.read_text()), signal.SIGKILL)
            pid.unlink()
            (state / "removed").write_text("yes")
        sys.exit(0)
    sys.exit(0)
    """
)


def load_script():
    spec = importlib.util.spec_from_file_location("prometheus_scrape_check", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_with_fake(tmp_path: Path, mode: str):
    state = tmp_path / "state"
    bin_dir = tmp_path / "bin"
    state.mkdir()
    bin_dir.mkdir()
    (state / "fake_prom.py").write_text(FAKE_PROM)
    docker = bin_dir / "docker"
    docker.write_text(f"#!{sys.executable}\n{FAKE_DOCKER}")
    docker.chmod(0o755)
    token = tmp_path / "token"
    token.write_text(TOKEN + "\n")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_STATE": str(state),
        "FAKE_MODE": mode,
    }
    out = tmp_path / "out"
    try:
        result = subprocess.run(  # noqa: S603 - argv built in the test
            [
                sys.executable,
                str(SCRIPT),
                "--out",
                str(out),
                "--agent",
                "127.0.0.1:54321",
                "--token-file",
                str(token),
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )
    finally:
        pid = state / "pid"
        if pid.exists():
            os.killpg(int(pid.read_text()), 9)
    return result, out, state


def all_output(result, out: Path) -> str:
    files = "".join(p.read_text() for p in out.iterdir() if p.is_file())
    return result.stdout + result.stderr + files


def test_added_target_scraped_without_reload_passes_and_cleans_up(tmp_path):
    result, out, state = run_with_fake(tmp_path, "ok")
    assert result.returncode == 0, result.stderr
    report = json.loads((out / "targets-after.json").read_text())
    assert report["active_instances"] == ["100.64.0.10:8787", "127.0.0.1:54321"]
    assert report["scrape_url"] == "http://127.0.0.1:54321/metrics"
    assert report["job"] == "mlc-agent"
    assert (state / "removed").exists()
    assert TOKEN not in all_output(result, out)


def test_prometheus_listens_only_on_loopback(tmp_path):
    result, _, state = run_with_fake(tmp_path, "ok")
    assert result.returncode == 0, result.stderr
    argv = (state / "argv").read_text().splitlines()
    listen = [a for a in argv if a.startswith("--web.listen-address=")]
    assert len(listen) == 1
    assert listen[0].split("=", 1)[1].rsplit(":", 1)[0] == "127.0.0.1"
    assert not any("0.0.0.0" in a for a in argv)  # noqa: S104 - asserting it is absent


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("reload", "config was reloaded"),
        ("unauthorized", "agent refused the token"),
        ("wrongjob", "wrong scrape url or job"),
        ("duplicate", "target count did not grow by one"),
    ],
)
def test_each_failed_check_exits_one_and_keeps_the_report(tmp_path, mode, message):
    result, out, state = run_with_fake(tmp_path, mode)
    assert result.returncode == 1
    assert f"FAIL: {message}" in result.stderr
    assert json.loads((out / "promtool.json").read_text())["rc"] == 0
    assert (out / "targets-after.json").exists()
    assert (out / "prometheus.log").read_text().strip() == "fake prometheus log"
    assert (state / "removed").exists()
    assert TOKEN not in all_output(result, out)


def test_non_json_reply_from_prometheus_fails_and_still_writes_the_report(tmp_path):
    result, out, state = run_with_fake(tmp_path, "badjson")
    assert result.returncode != 0
    assert json.loads((out / "promtool.json").read_text())["rc"] == 0
    assert (out / "prometheus.log").exists()
    assert (state / "removed").exists()
    assert TOKEN not in all_output(result, out)


def test_wait_for_times_out_with_a_readable_message():
    module = load_script()
    with pytest.raises(SystemExit, match="timed out waiting for the thing"):
        module.wait_for("the thing", lambda: None, timeout=0.2)


def test_wait_for_retries_through_connection_errors():
    module = load_script()
    calls = []

    def probe():
        calls.append(1)
        if len(calls) < 2:
            raise ConnectionRefusedError
        return ["ready"]

    assert module.wait_for("ready", probe, timeout=5) == ["ready"]
