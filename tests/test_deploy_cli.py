import json
import os
import secrets
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
import urllib.request
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from live_snapshot import write_live_snapshot
from own_port import closed_port, start_on_own_port

from mlc.deploy.checks import _get, failed_check, reported_live_mode
from mlc.deploy.cli import run
from mlc.deploy.hosts import Host

TOKEN = secrets.token_urlsafe(32)
STUB = """#!{python}
import json, os, sys
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(json.dumps([os.path.basename(sys.argv[0]), *sys.argv[1:]]) + "\\n")
fail = os.environ.get("STUB_FAIL_DEPLOY", "")
rollback = any("_rollback" in arg for arg in sys.argv)
bad = os.environ.get("STUB_FAIL_ROLLBACK", "")
if rollback and bad and bad in sys.argv:
    sys.exit(4)
sys.exit(3 if fail and fail in sys.argv and not rollback else 0)
"""


def script(name):
    path = shutil.which(name, path=sysconfig.get_path("scripts"))
    assert path, f"{name} is not installed; run `uv sync`"
    return path


def read_health(port, timeout_s):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=timeout_s) as reply:  # noqa: S310 - local test agent
        return json.loads(reply.read())


def health(port):
    try:
        return read_health(port, 1)
    except OSError:
        return None


def wait_for(what, probe, deadline_s=20.0):
    deadline = time.monotonic() + deadline_s
    while time.monotonic() < deadline:
        if probe():
            return
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


@contextmanager
def process(argv, env, output):
    with output.open("w") as sink:
        proc = subprocess.Popen(argv, env=env, stdout=sink, stderr=subprocess.STDOUT)  # noqa: S603 - fixed argv from this test, no shell
        try:
            yield proc
        finally:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(5)


def agent_env(ipc_root, name, port):
    dropped = ("MLC_", "DISPLAY", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE")
    env = {k: v for k, v in os.environ.items() if not k.startswith(dropped)}
    return env | {
        "MLC_BIND": "127.0.0.1",
        "MLC_PORT": str(port),
        "MLC_TOKEN": TOKEN,
        "MLC_STATE_FILE": str(ipc_root / f"{name}.json"),
        "MLC_COMMAND_ENDPOINT": f"ipc://{ipc_root}/{name}-command",
    }


def start_agent(stack, ipc_root, name):
    log = ipc_root / f"{name}.out"

    def launch(port):
        env = agent_env(ipc_root, name, port)
        return stack.enter_context(process([script("mlc-agent")], env, log))

    return start_on_own_port(launch, log)


@pytest.fixture(scope="module")
def agents():
    ipc_root = Path(tempfile.mkdtemp(prefix="mlcd", dir="/tmp"))  # noqa: S108 - AF_UNIX socket paths are limited to 107 bytes
    ports = {}
    with ExitStack() as stack:
        stack.enter_context(
            process(
                [
                    script("mlc-fake-bot"),
                    "--scenario=hunt",
                    "--rate=20",
                    f"--state-endpoint=ipc://{ipc_root}/telemetry",
                    f"--command-endpoint=ipc://{ipc_root}/good-command",
                    f"--state-file={ipc_root / 'good.json'}",
                ],
                agent_env(ipc_root, "good", 0),
                ipc_root / "bot.out",
            )
        )
        wait_for("fake bot state", (ipc_root / "good.json").exists)
        snapshot = json.loads((ipc_root / "good.json").read_text())
        live_file = ipc_root / "live.json"
        write_live_snapshot(live_file, snapshot)
        for name in ("good", "nobot", "live"):
            _, ports[name] = start_agent(stack, ipc_root, name)
        wait_for("good agent", lambda: (health(ports["good"]) or {}).get("bot") == "ok")
        wait_for("no-bot agent", lambda: (health(ports["nobot"]) or {}).get("bot") == "no_bot")
        wait_for("live agent", lambda: health(ports["live"]) is not None)
        yield ports | {"dead": stack.enter_context(closed_port()), "live_file": live_file}
    shutil.rmtree(ipc_root, ignore_errors=True)


@pytest.fixture
def stubs(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("ansible-playbook", "ansible"):
        path = bin_dir / name
        path.write_text(STUB.format(python=sys.executable))
        path.chmod(0o755)
    log = tmp_path / "ansible.log"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STUB_LOG", str(log))
    monkeypatch.setenv("MLC_TOKEN", TOKEN)
    monkeypatch.delenv("STUB_FAIL_DEPLOY", raising=False)
    monkeypatch.delenv("STUB_FAIL_ROLLBACK", raising=False)

    def calls():
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines()]

    return calls


def inventory(tmp_path, ports, canary="laptop2", **kinds):
    names = ["laptop1", "laptop2", "laptop3", "laptop4"]
    hosts = {
        name: {"ansible_host": "127.0.0.1", "agent_service_port": ports[kinds.get(name, "good")]}
        for name in names
    }
    data = {
        "all": {
            "children": {
                "laptops": {"hosts": hosts},
                "canary": {"hosts": {canary: None}},
                "ci": {"hosts": {"mlc-ci": {"ansible_host": "127.0.0.1"}}},
            }
        }
    }
    path = tmp_path / "inventory.yml"
    path.write_text(json.dumps(data))
    return path


def summary(calls):
    out = []
    for call in calls:
        if call[0] == "ansible":
            out.append(("start-bot", call[1]))
            continue
        host = call[call.index("--limit") + 1]
        extra = json.loads(call[call.index("-e") + 1])
        action = "rollback" if any(k.endswith("_rollback") for k in extra) else "deploy"
        out.append((action, call[3], host))
    return out


def deploy(kind, ref, inv, *extra):
    return run([kind, ref, "--inventory", str(inv), "--playbook-dir", "infra/ansible", *extra])


def test_bot_happy_path_goes_canary_first_then_one_host_at_a_time(tmp_path, agents, stubs):
    assert deploy("bot", "v1.2.0", inventory(tmp_path, agents)) == 0
    assert summary(stubs()) == [
        ("deploy", "bot_release.yml", "laptop2"),
        ("start-bot", "laptop2"),
        ("deploy", "bot_release.yml", "laptop1"),
        ("start-bot", "laptop1"),
        ("deploy", "bot_release.yml", "laptop3"),
        ("start-bot", "laptop3"),
        ("deploy", "bot_release.yml", "laptop4"),
        ("start-bot", "laptop4"),
    ]
    first = stubs()[0]
    assert json.loads(first[first.index("-e") + 1]) == {"bot_release_ref": "v1.2.0"}
    assert Path(first[first.index("-i") + 1]).is_absolute()


def test_agent_happy_path_passes_agent_ref_and_starts_nothing(tmp_path, agents, stubs):
    sha = "a" * 40
    assert deploy("agent", sha, inventory(tmp_path, agents, canary="laptop4")) == 0
    calls = stubs()
    assert [c[0] for c in calls] == ["ansible-playbook"] * 4
    assert [h for _, _, h in summary(calls)] == ["laptop4", "laptop1", "laptop2", "laptop3"]
    assert {json.loads(c[c.index("-e") + 1])["agent_ref"] for c in calls} == {sha}


def test_canary_failure_rolls_back_the_canary_and_touches_nothing_else(
    tmp_path, agents, stubs, capsys
):
    inv = inventory(tmp_path, agents, laptop2="dead")
    assert deploy("agent", "b" * 40, inv, "--check-timeout", "1.5") == 1
    assert summary(stubs()) == [
        ("deploy", "agent_service.yml", "laptop2"),
        ("rollback", "agent_service.yml", "laptop2"),
    ]
    err = capsys.readouterr().err
    assert "laptop2 failed check health" in err
    assert "rolled back" in err


def test_agent_deploy_passes_when_the_bot_is_not_running(tmp_path, agents, stubs):
    inv = inventory(tmp_path, agents, laptop2="nobot")
    assert deploy("agent", "d" * 40, inv, "--check-timeout", "5") == 0
    assert ("rollback", "agent_service.yml", "laptop2") not in summary(stubs())


def test_agent_check_without_bot_still_needs_a_healthy_agent(tmp_path, agents, stubs, capsys):
    inv = inventory(tmp_path, agents, laptop2="dead")
    assert deploy("agent", "d" * 40, inv, "--check-timeout", "1.5") == 1
    assert "laptop2 failed check health" in capsys.readouterr().err


def test_agent_check_still_refuses_a_running_bot_in_live_mode(agents):
    host = Host("laptop1", "127.0.0.1", agents["live"])
    assert _get(host, "/state", TOKEN, 2)["snapshot"]["ts"] <= time.time()
    write_live_snapshot(agents["live_file"], json.loads(agents["live_file"].read_text()))
    assert "live_mode is True" in failed_check(host, TOKEN, 2, bot_optional=True)


def test_bot_deploy_still_fails_when_the_bot_is_not_running():
    host = Host("laptop1", "127.0.0.1", 1)
    assert failed_check(host, TOKEN, 1, bot_optional=False).startswith("health:")


def test_first_install_failure_reports_one_error_and_names_the_state(
    tmp_path, agents, stubs, monkeypatch, capsys
):
    monkeypatch.setenv("STUB_FAIL_ROLLBACK", "laptop2")
    inv = inventory(tmp_path, agents, laptop2="dead")
    assert deploy("agent", "e" * 40, inv, "--check-timeout", "1.5") == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert len([line for line in err if "mlc-deploy:" in line]) == 1
    assert "rollback exited 4, so the new release stays installed" in err[-1]


def test_later_host_failure_rolls_back_that_host_and_stops(tmp_path, agents, stubs, capsys):
    inv = inventory(tmp_path, agents, laptop3="nobot")
    assert deploy("bot", "v2", inv, "--check-timeout", "1.5") == 1
    assert summary(stubs()) == [
        ("deploy", "bot_release.yml", "laptop2"),
        ("start-bot", "laptop2"),
        ("deploy", "bot_release.yml", "laptop1"),
        ("start-bot", "laptop1"),
        ("deploy", "bot_release.yml", "laptop3"),
        ("start-bot", "laptop3"),
        ("rollback", "bot_release.yml", "laptop3"),
    ]
    rollback = stubs()[-1]
    assert json.loads(rollback[rollback.index("-e") + 1]) == {"bot_release_rollback": True}
    err = capsys.readouterr().err
    assert "laptop3 failed check state" in err
    assert "no_bot" in err


def test_failed_playbook_rolls_back_that_host_and_stops(
    tmp_path, agents, stubs, monkeypatch, capsys
):
    monkeypatch.setenv("STUB_FAIL_DEPLOY", "laptop1")
    assert deploy("agent", "c" * 40, inventory(tmp_path, agents)) == 1
    assert summary(stubs()) == [
        ("deploy", "agent_service.yml", "laptop2"),
        ("deploy", "agent_service.yml", "laptop1"),
        ("rollback", "agent_service.yml", "laptop1"),
    ]
    assert "laptop1 failed check playbook: agent_service.yml exited 3" in capsys.readouterr().err


def test_live_mode_on_any_host_refuses_before_any_playbook(tmp_path, agents, stubs, capsys):
    started = time.time()
    live_file = agents["live_file"]
    inv = inventory(tmp_path, agents, laptop4="live")
    write_live_snapshot(live_file, json.loads(live_file.read_text()))
    assert deploy("bot", "v3", inv) == 1
    assert stubs() == []
    assert "laptop4 reports live_mode true" in capsys.readouterr().err
    write_live_snapshot(live_file, json.loads(live_file.read_text()))
    assert run(["rollback", "bot", "--inventory", str(inv)]) == 1
    assert stubs() == []
    served = _get(Host("laptop4", "127.0.0.1", agents["live"]), "/state", TOKEN, 30)
    assert served["snapshot"]["ts"] >= started


def test_live_mode_turned_on_mid_rollout_stops_before_that_host(
    tmp_path, agents, stubs, monkeypatch, capsys
):
    inv = inventory(tmp_path, agents)
    import mlc.deploy.ansible_run as ansible_run
    import mlc.deploy.cli as cli

    deployed = []
    real_deploy = ansible_run.Ansible.deploy

    def record(self, kind, host, ref):
        deployed.append(host)
        return real_deploy(self, kind, host, ref)

    def live_after_canary(host, token, timeout=3.0):
        return host.name == "laptop1" and "laptop2" in deployed

    monkeypatch.setattr(ansible_run.Ansible, "deploy", record)
    monkeypatch.setattr(cli, "reported_live_mode", live_after_canary)
    assert deploy("agent", "d" * 40, inv) == 1
    assert summary(stubs()) == [("deploy", "agent_service.yml", "laptop2")]
    assert "refusing to deploy: laptop1 reports live_mode true" in capsys.readouterr().err


def test_rollback_runs_on_every_host_canary_first(tmp_path, agents, stubs):
    inv = inventory(tmp_path, agents, laptop3="dead")
    assert run(["rollback", "agent", "--inventory", str(inv)]) == 0
    assert summary(stubs()) == [
        ("rollback", "agent_service.yml", "laptop2"),
        ("rollback", "agent_service.yml", "laptop1"),
        ("rollback", "agent_service.yml", "laptop3"),
        ("rollback", "agent_service.yml", "laptop4"),
    ]
    first = stubs()[0]
    assert json.loads(first[first.index("-e") + 1]) == {"agent_rollback": True}


def test_never_sets_live_mode(tmp_path, agents, stubs):
    inv = inventory(tmp_path, agents, laptop3="nobot")
    deploy("bot", "v4", inv, "--check-timeout", "1")
    run(["rollback", "bot", "--inventory", str(inv)])
    assert stubs()
    sent = [call[call.index("-e") + 1] if "-e" in call else call[-1] for call in stubs()]
    assert len(sent) == len(stubs())
    assert not any("live" in arg for arg in sent)


@pytest.mark.parametrize(
    ("doc", "message"),
    [
        ({"laptops": {"hosts": {"a": None}}}, "exactly one host in group 'canary'"),
        (
            {"laptops": {"hosts": {"a": None}}, "canary": {"hosts": {"a": None, "b": None}}},
            "exactly one host",
        ),
        ({"laptops": {"hosts": {"a": None}}, "canary": {"hosts": {"z": None}}}, "not in group"),
        (
            {
                "laptops": {"hosts": {"a": {"agent_service_port": "x"}}},
                "canary": {"hosts": {"a": None}},
            },
            "agent_service_port must be a port number",
        ),
    ],
)
def test_bad_inventory_exits_2_before_any_playbook(tmp_path, stubs, capsys, doc, message):
    inv = tmp_path / "inv.yml"
    inv.write_text(json.dumps(doc))
    assert deploy("bot", "v1", inv) == 2
    assert message in capsys.readouterr().err
    assert stubs() == []


def test_missing_token_exits_2(tmp_path, agents, stubs, monkeypatch, capsys):
    monkeypatch.delenv("MLC_TOKEN")
    assert deploy("bot", "v1", inventory(tmp_path, agents)) == 2
    assert "MLC_TOKEN is not set" in capsys.readouterr().err
    assert stubs() == []


@pytest.mark.parametrize("ref", ["", "--upload-pack=x", "v1 v2", "v1\n"])
def test_bad_ref_is_refused_by_the_parser(tmp_path, stubs, ref):
    with pytest.raises(SystemExit) as exc:
        run(["bot", "--inventory", str(tmp_path / "inv.yml"), "--", ref])
    assert exc.value.code == 2
    assert stubs() == []


def test_entry_point_is_installed():
    done = subprocess.run(  # noqa: S603 - fixed argv
        [script("mlc-deploy"), "--help"], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0
    assert "{bot,agent,rollback}" in done.stdout


def test_ansible_that_cannot_start_counts_as_a_failed_playbook(
    tmp_path, agents, stubs, monkeypatch, capsys
):
    import mlc.deploy.ansible_run as ansible_run

    def missing(*args, **kwargs):
        raise FileNotFoundError("ansible-playbook")

    monkeypatch.setattr(ansible_run.subprocess, "run", missing)
    assert deploy("bot", "v1", inventory(tmp_path, agents)) == 1
    err = capsys.readouterr().err
    assert "laptop2 failed check playbook: bot_release.yml exited 127" in err
    assert "rollback exited 127" in err


@contextmanager
def odd_agent(replies):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = replies[self.path]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Host("odd", "127.0.0.1", server.server_port)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


@pytest.mark.parametrize(
    ("health", "state", "failure", "live"),
    [
        ("[]", "{}", "health: GET /health did not answer a JSON object", None),
        ("not json", "{}", "health: GET /health failed", None),
        ('{"agent": "ok"}', '{"status": "ok"}', "state: live_mode is None, not false", None),
        ('{"agent": "ok"}', '{"status": "ok", "snapshot": []}', "live_mode is None", None),
        ('{"agent": "ok"}', '{"status": "ok", "snapshot": {"bot": 1}}', "live_mode is None", None),
        (
            '{"agent": "ok"}',
            '{"status": "ok", "snapshot": {"bot": {"live_mode": "false"}}}',
            "live_mode is 'false'",
            None,
        ),
        ('{"agent": "ok"}', '{"snapshot": {"bot": {"live_mode": false}}}', "status is None", False),
        ('{"agent": "down"}', "{}", "health: agent is 'down'", None),
    ],
)
def test_malformed_agent_replies_fail_the_check_without_crashing(health, state, failure, live):
    with odd_agent({"/health": health, "/state": state}) as host:
        assert failure in failed_check(host, TOKEN, 2)
        assert reported_live_mode(host, TOKEN, 2) is live


def test_inventory_that_is_not_a_mapping_exits_2(tmp_path, stubs, capsys):
    inv = tmp_path / "inv.yml"
    inv.write_text("- laptop1\n- laptop2\n")
    assert deploy("bot", "v1", inv) == 2
    assert "exactly one host in group 'canary'" in capsys.readouterr().err
    assert stubs() == []


def test_bot_that_does_not_start_rolls_back_that_host(tmp_path, agents, stubs, monkeypatch, capsys):
    import mlc.deploy.ansible_run as ansible_run

    monkeypatch.setattr(ansible_run.Ansible, "start_bot", lambda self, host: 4)
    assert deploy("bot", "v1", inventory(tmp_path, agents)) == 1
    assert summary(stubs()) == [
        ("deploy", "bot_release.yml", "laptop2"),
        ("rollback", "bot_release.yml", "laptop2"),
    ]
    assert "laptop2 failed check start-bot: moonlight-bot start exited 4" in capsys.readouterr().err
