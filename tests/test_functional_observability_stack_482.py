from __future__ import annotations

import ast
import base64
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
VERIFY = REPO / "verify" / "scripts" / "mlc-verify"

STUB = """#!{python}
import sys
args = sys.argv[1:]
open({calls!r}, "a").write(" ".join(args) + "\\n")
if "--format" in args and "json" in args:
    sys.stdout.write({reply!r})
elif "up" in args:
    sys.exit(1)
"""


def load_driver():
    loader = SourceFileLoader("mlc_verify_driver_482", str(VERIFY))
    module = module_from_spec(spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def test_the_unfiltered_test_job_does_not_start_the_stack(tmp_path: Path) -> None:
    reply = json.dumps(
        {
            "services": {
                name: {"ports": [{"host_ip": "127.0.0.1", "target": port}]}
                for name, port in load_driver().OBS_PORTS.items()
            }
        }
    )
    calls = tmp_path / "calls.txt"
    calls.touch()
    stub = tmp_path / "docker"
    stub.write_text(STUB.format(python=sys.executable, calls=str(calls), reply=reply))
    stub.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MLC_", "PYTEST_"))}
    env["PATH"] = f"{tmp_path}{os.pathsep}{env['PATH']}"
    done = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "tests/test_observability_stack_verify.py",
            "-k",
            "test_crash_loop or test_a_required_variable or test_a_cancelled_run",
        ],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=100,
    )
    assert "3 skipped" in done.stdout, done.stdout
    started = [line for line in calls.read_text().splitlines() if " up " in f" {line} "]
    assert started == [], "a plain pytest run, as in python-tests on every PR, started the stack"


def test_a_restart_of_the_last_service_is_reported(monkeypatch) -> None:
    driver = load_driver()
    monkeypatch.setattr(
        driver.subprocess,
        "run",
        lambda args, **_: subprocess.CompletedProcess(
            args, 0, "running 1" if args[-1] == "grafana" else "running 0", ""
        ),
    )
    found = driver.unstable_containers(
        lambda args: subprocess.CompletedProcess(args, 0, args[-1], ""),
        ["prometheus", "alertmanager", "grafana"],
    )
    assert found == ["grafana: status and restart count running 1"]


def test_every_discovered_alertmanager_must_answer(monkeypatch) -> None:
    driver = load_driver()
    body = json.dumps(
        {
            "data": {
                "activeAlertmanagers": [
                    {"url": "http://alertmanager:9093/api/v2/alerts"},
                    {"url": "http://gone:9093/api/v2/alerts"},
                ]
            }
        }
    )
    monkeypatch.setattr(driver, "http_reply", lambda _url: (200, body))
    monkeypatch.setattr(driver.time, "sleep", lambda _s: None)

    def compose(args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, int("gone" in args[-1]), "", "")

    assert driver.prometheus_reaches_alertmanager(compose, 9090, timeout=0.05) is False


DRIVE_STUB = """#!{python}
import base64, json, os, sys, time
from pathlib import Path
here = Path({here!r})
args = sys.argv[1:]
env = {{k: v for k, v in os.environ.items() if k.startswith(("MLC_OBS_", "COMPOSE_"))}}
with open(here / "calls.jsonl", "a") as log:
    log.write(json.dumps({{"args": args, "env": env}}) + "\\n")
if "--format" in args and "json" in args:
    sys.stdout.write({reply!r})
elif "up" in args:
    hub = Path(env["MLC_OBS_HUB_SOCKET_DIR"])
    (here / "hub.json").write_text(json.dumps(os.listdir(hub)))
    (here / "up-started").touch()
    if {mode!r} == "hang":
        time.sleep(60)
    sys.exit(1)
elif "logs" in args:
    values = [
        Path(env[name]).read_text()
        for name in (
            "MLC_OBS_GRAFANA_PASSWORD_FILE",
            "MLC_OBS_AGENT_TOKEN_FILE",
            "MLC_OBS_HUB_ALERT_SECRET_FILE",
        )
    ]
    values.append(base64.b64encode(("admin:" + values[0]).encode()).decode())
    (here / "secrets.json").write_text(json.dumps(values))
    print("leak " + " ".join(values))
elif "down" in args:
    (here / "down-started").touch()
    time.sleep(1)
    (here / "down-finished").touch()
"""


def drive(tmp_path: Path, mode: str) -> tuple[list[str], dict]:
    repo = tmp_path / "repo"
    for part in ("infra/observability", "verify/scripts"):
        shutil.copytree(REPO / part, repo / part)
    render = "scripts/observability/render-alertmanager.py"
    (repo / render).parent.mkdir(parents=True)
    shutil.copy(REPO / render, repo / render)
    reply = json.dumps(
        {
            "services": {
                name: {"ports": [{"host_ip": "127.0.0.1", "target": port}]}
                for name, port in load_driver().OBS_PORTS.items()
            }
        }
    )
    stub = tmp_path / "docker"
    stub.write_text(
        DRIVE_STUB.format(python=sys.executable, here=str(tmp_path), reply=reply, mode=mode)
    )
    stub.chmod(0o755)
    env = os.environ | {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "MLC_VERIFY_RUN_ID": "ft482",
        "MLC_OBS_HUB_SOCKET_DIR": str(REPO),
        "MLC_OBS_RETENTION": "inherited",
        "COMPOSE_PROJECT_NAME": "mlc-observability",
    }
    command = [sys.executable, str(repo / "verify" / "scripts" / "mlc-verify")]
    return [*command, "observability", "ft"], env


def calls_of(tmp_path: Path) -> list[dict]:
    return [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text().splitlines()]


def wait_for(path: Path) -> None:
    deadline = time.monotonic() + 30
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert path.exists(), f"{path.name} never appeared"


def test_a_failed_up_redacts_every_secret_and_leaves_the_live_stack_alone(tmp_path: Path) -> None:
    command, env = drive(tmp_path, "fail")
    done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)  # noqa: S603
    assert done.returncode == 1, done.stdout + done.stderr
    assert "FAIL stack up and healthy" in done.stdout
    assert "leak [redacted] [redacted] [redacted] [redacted]" in done.stdout
    values = json.loads((tmp_path / "secrets.json").read_text())
    saved = "".join(
        f.read_text() for f in (tmp_path / "repo" / ".verify-evidence").rglob("*") if f.is_file()
    )
    assert not [v for v in values if v in done.stdout + done.stderr + saved]
    calls = calls_of(tmp_path)
    for call in calls:
        assert call["args"][:3] == ["compose", "-p", "mlc-obs-verify-ft482"]
    last_env = calls[-1]["env"]
    assert "COMPOSE_PROJECT_NAME" not in last_env
    assert "MLC_OBS_RETENTION" not in last_env
    assert json.loads((tmp_path / "hub.json").read_text()) == []
    assert not Path(last_env["MLC_OBS_HUB_SOCKET_DIR"]).parent.exists()
    assert base64.b64decode(values[3]).decode() == f"admin:{values[0]}"


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_a_cancel_during_up_removes_the_stack_even_if_signalled_again(
    tmp_path: Path, number: signal.Signals
) -> None:
    command, env = drive(tmp_path, "hang")
    process = subprocess.Popen(  # noqa: S603
        command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        wait_for(tmp_path / "up-started")
        process.send_signal(number)
        wait_for(tmp_path / "down-started")
        process.send_signal(signal.SIGTERM)
        process.send_signal(signal.SIGINT)
        assert process.wait(30) != 0
    finally:
        if process.poll() is None:
            process.kill()
    assert (tmp_path / "down-finished").exists()
    last = calls_of(tmp_path)[-1]
    assert last["args"][-3:] == ["down", "-v", "--remove-orphans"]
    assert not Path(last["env"]["MLC_OBS_HUB_SOCKET_DIR"]).parent.exists()


def observability_steps() -> list[dict]:
    workflow = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text())
    return workflow["jobs"]["observability-compose"]["steps"]


def test_only_the_path_filtered_step_opts_in_to_the_real_docker_tests() -> None:
    found = []
    for path in (REPO / ".github" / "workflows").glob("*.yml"):
        workflow = yaml.safe_load(path.read_text())
        assert "MLC_DOCKER_TESTS" not in str(workflow.get("env", ""))
        for name, job in workflow["jobs"].items():
            assert "MLC_DOCKER_TESTS" not in str(job.get("env", ""))
            found += [
                (path.name, name, step.get("if"))
                for step in job.get("steps", [])
                if "MLC_DOCKER_TESTS" in str(step)
            ]
    assert found == [("ci.yml", "observability-compose", "steps.stack.outputs.changed == 'true'")]


def test_the_cleanup_step_removes_every_project_the_job_can_start(tmp_path: Path) -> None:
    tree = ast.parse((REPO / "tests" / "test_observability_stack_verify.py").read_text())
    cases = {
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "real_run_id"
    }
    assert cases, "no real-Docker test names its project through real_run_id"
    cleanup = observability_steps()[-1]
    assert cleanup["if"].startswith("always()")
    calls = tmp_path / "calls.txt"
    stub = tmp_path / "docker"
    stub.write_text(STUB.format(python=sys.executable, calls=str(calls), reply=""))
    stub.chmod(0o755)
    env = os.environ | {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "MLC_VERIFY_RUN_ID": "77-1",
    }
    subprocess.run(["bash", "-e", "-c", cleanup["run"]], env=env, check=True, timeout=30)  # noqa: S603, S607
    removed = []
    for line in calls.read_text().splitlines():
        args = line.split()
        assert args[:2] == ["compose", "-p"]
        assert args[3:] == ["down", "-v", "--remove-orphans"]
        removed.append(args[2])
    assert set(removed) == {"mlc-obs-verify-77-1"} | {f"mlc-obs-verify-77-1-{c}" for c in cases}
