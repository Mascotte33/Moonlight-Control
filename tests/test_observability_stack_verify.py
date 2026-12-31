from __future__ import annotations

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
WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"
SOCAT = (
    "alpine/socat:1.8.0.3@sha256:beb4a68d9e4fe6b0f21ea774a0fde6c31f580dde6368939ed70100c5385b015e"
)
CONFIG_SAMPLE = {
    "services": {
        "alertmanager": {
            "ports": [
                {
                    "mode": "ingress",
                    "host_ip": "127.0.0.1",
                    "target": 9093,
                    "published": "9093",
                    "protocol": "tcp",
                }
            ]
        },
        "hub-relay": {},
    }
}
ALERTMANAGERS_SAMPLE = (
    '{"status":"success","data":{"activeAlertmanagers":'
    '[{"url":"http://alertmanager:9093/api/v2/alerts"}],"droppedAlertmanagers":[]}}'
)


def load_driver():
    loader = SourceFileLoader("mlc_verify_driver", str(VERIFY))
    module = module_from_spec(spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


needs_docker = pytest.mark.skipif(
    os.environ.get("MLC_DOCKER_TESTS") != "1" or shutil.which("docker") is None,
    reason="starts the real stack; set MLC_DOCKER_TESTS=1 where Docker is available",
)


def real_run_id(case: str) -> str:
    return f"{os.environ.get('MLC_VERIFY_RUN_ID') or os.getpid()}-{case}"


def stack_job() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["observability-compose"]


def git(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    return subprocess.run(  # noqa: S603
        ["git", *identity, *args],  # noqa: S607
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def path_filter(tmp_path: Path, changed: str, base: str | None = None) -> str:
    step = next(s for s in stack_job()["steps"] if s.get("id") == "stack")
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    start = git(repo, "rev-parse", "HEAD")
    target = repo / changed
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    output = tmp_path / "output"
    output.touch()
    env = {**os.environ, "BASE": start if base is None else base, "GITHUB_OUTPUT": str(output)}
    subprocess.run(["bash", "-e", "-c", step["run"]], cwd=repo, env=env, check=True)  # noqa: S603, S607
    return output.read_text()


@pytest.mark.parametrize(
    "changed",
    [
        "infra/observability/rules/mlc.yml",
        "verify/scripts/mlc-verify",
        "src/mlc/observability/teardown.py",
        "tests/test_observability_stack_verify.py",
        "scripts/observability/render-alertmanager.py",
        ".github/workflows/ci.yml",
    ],
)
def test_path_filter_starts_the_stack_for_a_stack_change(tmp_path: Path, changed: str) -> None:
    assert path_filter(tmp_path, changed) == "changed=true\n"


@pytest.mark.parametrize(
    "changed", ["src/mlc/agent/app.py", "docs/plan.md", "verify/features/hub.md"]
)
def test_path_filter_skips_the_stack_for_other_changes(tmp_path: Path, changed: str) -> None:
    assert path_filter(tmp_path, changed) == ""


@pytest.mark.parametrize("base", ["", "0" * 40])
def test_path_filter_starts_the_stack_when_the_base_is_unusable(tmp_path: Path, base: str) -> None:
    assert path_filter(tmp_path, "docs/plan.md", base) == "changed=true\n"


def test_ci_runs_the_stack_only_when_changed_and_always_removes_it() -> None:
    job = stack_job()
    steps = job["steps"]
    after = steps[next(i for i, s in enumerate(steps) if s.get("id") == "stack") + 1 :]
    assert all("steps.stack.outputs.changed == 'true'" in s["if"] for s in after)
    run = next(s for s in after if "mlc-verify observability" in s.get("run", ""))
    cleanup = after[-1]
    assert cleanup["if"].startswith("always()")
    assert "down -v --remove-orphans" in cleanup["run"]
    assert '"mlc-obs-verify-$MLC_VERIFY_RUN_ID"' in cleanup["run"]
    assert run["env"] == cleanup["env"]
    assert run["timeout-minutes"] <= 5


def test_ci_runs_the_real_docker_tests_only_when_the_stack_changed() -> None:
    steps = stack_job()["steps"]
    tests = next(s for s in steps if "pytest" in s.get("run", ""))
    assert "tests/test_observability_stack_verify.py" in tests["run"]
    assert tests["if"] == "steps.stack.outputs.changed == 'true'"
    assert tests["env"]["MLC_DOCKER_TESTS"] == "1"
    cleanup = steps[-1]
    assert tests["env"]["MLC_VERIFY_RUN_ID"] == cleanup["env"]["MLC_VERIFY_RUN_ID"]
    for case in ("crash", "unset", "cancel"):
        assert f"-{case}" in cleanup["run"]


@pytest.mark.parametrize("failing", [None, 1, 4])
def test_cleanup_tries_every_project_and_reports_a_failed_one(
    tmp_path: Path, failing: int | None
) -> None:
    calls = tmp_path / "calls"
    calls.touch()
    stub = tmp_path / "docker"
    stub.write_text(f'#!/bin/sh\necho "$3" >> {calls}\n[ "$(wc -l < {calls})" != "{failing}" ]\n')
    stub.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "MLC_VERIFY_RUN_ID": "7-1",
    }
    done = subprocess.run(  # noqa: S603
        ["bash", "-e", "-c", stack_job()["steps"][-1]["run"]],  # noqa: S607
        env=env,
    )
    assert calls.read_text().split() == [
        f"mlc-obs-verify-7-1{case}" for case in ("", "-crash", "-unset", "-cancel")
    ]
    assert done.returncode == (0 if failing is None else 1)


def test_the_job_limit_leaves_room_beyond_the_step_limits() -> None:
    job = stack_job()
    limits = sum(step.get("timeout-minutes", 0) for step in job["steps"])
    assert job["timeout-minutes"] >= limits + 5


def test_override_moves_published_ports_to_free_loopback_ports() -> None:
    override, ports, unsafe = load_driver().loopback_override(json.dumps(CONFIG_SAMPLE))
    assert unsafe == []
    assert list(ports) == ["alertmanager"]
    assert f"ports: !override\n      - 127.0.0.1:{ports['alertmanager']}:9093\n" in override


@pytest.mark.parametrize("host", [None, "0.0.0.0", "100.64.0.1"])  # noqa: S104
def test_override_reports_a_port_not_shipped_on_loopback(host: str | None) -> None:
    entry = {"target": 9093} | ({"host_ip": host} if host else {})
    config = {"services": {"alertmanager": {"ports": [entry]}}}
    override, _, unsafe = load_driver().loopback_override(json.dumps(config))
    assert unsafe == ["alertmanager:9093"]
    assert "- 127.0.0.1:" in override


def test_alertmanager_urls_reads_a_real_prometheus_reply() -> None:
    assert load_driver().alertmanager_urls(ALERTMANAGERS_SAMPLE) == [
        "http://alertmanager:9093/api/v2/alerts"
    ]


@pytest.mark.parametrize(
    "body",
    [
        "",
        "timed out",
        "[]",
        "null",
        "{}",
        '{"data": null}',
        '{"data": {}}',
        '{"data": {"activeAlertmanagers": null}}',
        '{"data": {"activeAlertmanagers": ["x"]}}',
        '{"data": {"activeAlertmanagers": [{}]}}',
        '{"data": {"activeAlertmanagers": [{"url": 3}]}}',
        '{"status": "error", "error": "unavailable"}',
    ],
)
def test_alertmanager_urls_is_empty_for_a_bad_reply(body: str) -> None:
    assert load_driver().alertmanager_urls(body) == []


@pytest.mark.parametrize(
    ("reply", "exit_code", "reached"),
    [(ALERTMANAGERS_SAMPLE, 0, True), (ALERTMANAGERS_SAMPLE, 1, False), ("{}", 0, False)],
)
def test_reach_needs_a_discovered_alertmanager_that_answers(
    monkeypatch: pytest.MonkeyPatch, reply: str, exit_code: int, reached: bool
) -> None:
    driver = load_driver()
    monkeypatch.setattr(driver, "http_reply", lambda _url: (200, reply))
    monkeypatch.setattr(driver.time, "sleep", lambda _s: None)

    def compose(args: list[str]) -> subprocess.CompletedProcess[str]:
        assert args[-1] == "--url=http://alertmanager:9093"
        return subprocess.CompletedProcess(args, exit_code, "", "")

    assert driver.prometheus_reaches_alertmanager(compose, 9090, timeout=0.05) is reached


@pytest.mark.parametrize(
    ("ids", "state", "stable"),
    [
        ("abc\n", "running 0", True),
        ("abc\n", "running 2", False),
        ("abc\n", "restarting 1", False),
        ("abc\n", "exited 0", False),
        ("abc\n", "", False),
        ("", "running 0", False),
    ],
)
def test_a_container_that_exited_or_restarted_is_reported(
    monkeypatch: pytest.MonkeyPatch, ids: str, state: str, stable: bool
) -> None:
    driver = load_driver()
    monkeypatch.setattr(
        driver.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, state, "")
    )
    found = driver.unstable_containers(
        lambda args: subprocess.CompletedProcess(args, 0, ids, ""), ["alertmanager"]
    )
    assert (found == []) is stable


def copy_repo(tmp_path: Path) -> Path:
    for part in ("infra/observability", "verify/scripts"):
        shutil.copytree(REPO / part, tmp_path / part)
    render = "scripts/observability/render-alertmanager.py"
    (tmp_path / render).parent.mkdir(parents=True)
    shutil.copy(REPO / render, tmp_path / render)
    return tmp_path


def edit_compose(repo: Path, change) -> None:
    path = repo / "infra" / "observability" / "compose.yml"
    compose = yaml.safe_load(path.read_text())
    change(compose)
    path.write_text(yaml.safe_dump(compose))


def command(repo: Path) -> list[str]:
    return [sys.executable, str(repo / "verify" / "scripts" / "mlc-verify"), "observability", "t"]


def left_over(run_id: str) -> str:
    label = f"label=com.docker.compose.project=mlc-obs-verify-{run_id}"
    return "".join(
        subprocess.run(  # noqa: S603
            ["docker", *kind, "-q", "--filter", label],  # noqa: S607
            capture_output=True,
            text=True,
        ).stdout
        for kind in (["ps", "-a"], ["volume", "ls"], ["network", "ls"])
    )


@needs_docker
def test_crash_loop_and_unreachable_alertmanager_fail_with_redacted_logs(tmp_path: Path) -> None:
    repo = copy_repo(tmp_path)

    def add_crash_loop(compose: dict) -> None:
        compose["services"]["crash"] = {
            "image": SOCAT,
            "restart": "unless-stopped",
            "entrypoint": ["sh", "-c", "cat /run/secrets/hub_alert_secret; echo boom; exit 1"],
            "secrets": ["hub_alert_secret"],
        }

    edit_compose(repo, add_crash_loop)
    prometheus = repo / "infra" / "observability" / "prometheus.yml"
    prometheus.write_text(prometheus.read_text().replace("alertmanager:9093", "alertmanager:9999"))
    run_id = real_run_id("crash")
    done = subprocess.run(  # noqa: S603
        command(repo),
        env=os.environ | {"MLC_VERIFY_RUN_ID": run_id},
        capture_output=True,
        text=True,
        timeout=280,
    )
    assert done.returncode == 1, done.stdout + done.stderr
    assert "FAIL no container exits or restarts" in done.stdout
    assert "DETAIL crash: status and restart count" in done.stdout
    assert "FAIL Prometheus reaches Alertmanager" in done.stdout
    assert "PASS stack removed" in done.stdout
    assert "boom" in done.stdout
    assert "[redacted]boom" in done.stdout
    assert left_over(run_id) == ""


@needs_docker
def test_a_required_variable_mlc_verify_does_not_set_fails_before_up(tmp_path: Path) -> None:
    repo = copy_repo(tmp_path)

    def require(compose: dict) -> None:
        compose["services"]["hub-relay"]["environment"] = {"NEW": "${MLC_OBS_NEW?set it}"}

    edit_compose(repo, require)
    (repo / "infra" / "observability" / ".env").write_text("MLC_OBS_NEW=from-dot-env\n")
    run_id = real_run_id("unset")
    done = subprocess.run(  # noqa: S603
        command(repo),
        env=os.environ | {"MLC_VERIFY_RUN_ID": run_id, "MLC_OBS_NEW": "inherited"},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 1, done.stdout + done.stderr
    assert "FAIL every compose variable is set by mlc-verify" in done.stdout
    assert "MLC_OBS_NEW" in done.stdout
    assert not list((repo / ".verify-evidence").rglob("up.log"))
    assert left_over(run_id) == ""


@needs_docker
def test_a_cancelled_run_still_removes_its_containers_and_volumes(tmp_path: Path) -> None:
    repo = copy_repo(tmp_path)
    run_id = real_run_id("cancel")
    process = subprocess.Popen(  # noqa: S603
        command(repo),
        env=os.environ | {"MLC_VERIFY_RUN_ID": run_id},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 180
        while not left_over(run_id) and time.monotonic() < deadline:
            time.sleep(0.5)
        assert left_over(run_id)
        process.send_signal(signal.SIGTERM)
        assert process.wait(120) != 0
    finally:
        if process.poll() is None:
            process.kill()
    assert left_over(run_id) == ""


STUB = """#!{python}
import sys
args = sys.argv[1:]
open({calls!r}, "a").write(" ".join(args) + "\\n")
if "--format" in args and "json" in args:
    sys.stdout.write({reply!r})
"""


@pytest.mark.parametrize(
    "reply",
    [
        "",
        "not json",
        "[]",
        "{}",
        '{"services": []}',
        '{"services": {"a": null}}',
        '{"services": {"a": {"ports": [{"host_ip": "127.0.0.1"}]}}}',
        '{"services": {"a": {"ports": [{"target": "x"}]}}}',
        '{"services": {"a": {"ports": ["9090:9090"]}}}',
    ],
)
def test_an_unreadable_compose_config_fails_without_starting_the_stack(
    tmp_path: Path, reply: str
) -> None:
    repo = copy_repo(tmp_path / "repo")
    calls = tmp_path / "calls.txt"
    stub = tmp_path / "docker"
    stub.write_text(STUB.format(python=sys.executable, calls=str(calls), reply=reply))
    stub.chmod(0o755)
    done = subprocess.run(  # noqa: S603
        command(repo),
        env=os.environ | {"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 1, done.stdout + done.stderr
    assert "FAIL stack up and healthy" in done.stdout
    assert "PASS stack removed" in done.stdout
    assert " up " not in calls.read_text()


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("docker", 30), OSError("gone")])
def test_a_hung_or_missing_inspect_is_reported_and_the_next_service_is_checked(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    driver = load_driver()

    def inspect(*_args: object, **_kwargs: object) -> None:
        raise error

    monkeypatch.setattr(driver.subprocess, "run", inspect)
    found = driver.unstable_containers(
        lambda args: subprocess.CompletedProcess(args, 0, "abc", ""), ["grafana", "prometheus"]
    )
    assert [line.split(":")[0] for line in found] == ["grafana", "prometheus"]
