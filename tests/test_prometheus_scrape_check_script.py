from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "ci" / "prometheus-scrape-check.py"


def fake_docker(bin_dir: Path, body: str) -> None:
    bin_dir.mkdir()
    exe = bin_dir / "docker"
    exe.write_text(f"#!/bin/sh\n{body}\n")
    exe.chmod(0o755)


def run(tmp_path: Path, path: str, *extra: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PATH": path}
    return subprocess.run(  # noqa: S603 - argv built in the test
        [sys.executable, str(SCRIPT), "--out", str(tmp_path / "out"), *extra],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )


def test_missing_docker_fails_cleanly_and_still_writes_the_report(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    result = run(tmp_path, str(empty))
    assert result.returncode == 1
    assert "Traceback" not in result.stderr
    report = json.loads((tmp_path / "out" / "promtool.json").read_text())
    assert report["rc"] == 127
    assert (tmp_path / "out" / "prometheus.log").exists()


def test_failing_promtool_fails_and_records_its_output(tmp_path):
    fake_docker(tmp_path / "bin", 'echo "FAILED: bad config" >&2; exit 1')
    result = run(tmp_path, str(tmp_path / "bin"))
    assert result.returncode == 1
    report = json.loads((tmp_path / "out" / "promtool.json").read_text())
    assert report["rc"] == 1
    assert "FAILED: bad config" in report["stderr"]


def test_prometheus_that_does_not_start_fails_without_a_traceback(tmp_path):
    body = 'case "$*" in *promtool*) echo SUCCESS;; *" -d "*) echo "no image" >&2; exit 125;; esac'
    fake_docker(tmp_path / "bin", body)
    result = run(tmp_path, str(tmp_path / "bin"))
    assert result.returncode == 1
    assert "prometheus did not start" in result.stderr
    assert "Traceback" not in result.stderr


def test_token_from_the_token_file_never_reaches_the_output(tmp_path):
    token = tmp_path / "token"
    token.write_text("t" * 8 + "0123456789abcdef0123456789abcdef")
    fake_docker(tmp_path / "bin", 'echo "FAILED: x" >&2; exit 1')
    result = run(tmp_path, str(tmp_path / "bin"), "--token-file", str(token))
    out = tmp_path / "out"
    text = result.stdout + result.stderr + "".join(p.read_text() for p in out.iterdir())
    assert token.read_text() not in text
