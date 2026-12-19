import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from test_deploy_cli import TOKEN, deploy, inventory, stubs, summary

from mlc.deploy.checks import failed_check, wait_until_checked
from mlc.deploy.hosts import Host

__all__ = ["stubs"]


def snapshot(live):
    bot = {} if live == "missing" else {"live_mode": live}
    return {"bot": bot}


BODIES = {
    "good": ({"agent": "ok", "bot": "ok"}, {"status": "ok", "snapshot": snapshot(False)}),
    "nobot": ({"agent": "ok", "bot": "no_bot"}, {"status": "no_bot", "snapshot": None}),
    "stale": ({"agent": "ok", "bot": "stale"}, {"status": "stale", "snapshot": snapshot(False)}),
    "invalid": ({"agent": "ok", "bot": "invalid"}, {"status": "invalid", "snapshot": None}),
    "unreadable": (
        {"agent": "ok", "bot": "unreadable"},
        {"status": "unreadable", "snapshot": None},
    ),
    "live": ({"agent": "ok", "bot": "ok"}, {"status": "ok", "snapshot": snapshot(True)}),
    "nolive": ({"agent": "ok", "bot": "ok"}, {"status": "ok", "snapshot": snapshot("missing")}),
    "sick_nobot": ({"agent": "down", "bot": "no_bot"}, {"status": "no_bot", "snapshot": None}),
}


class FakeAgents:
    def __init__(self):
        self.servers = {}
        self.ports = {}
        self.overrides = {}

    def start(self, kind):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                current = fake.overrides.get(kind, kind)
                health, state = BODIES[current]
                if self.path == "/health":
                    body = health
                elif self.path == "/state":
                    if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                        self.send_response(401)
                        self.end_headers()
                        return
                    body = state
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        self.servers[kind] = server
        self.ports[kind] = server.server_address[1]

    def stop(self):
        for server in self.servers.values():
            server.shutdown()
            server.server_close()


@pytest.fixture
def fakes():
    agents = FakeAgents()
    for kind in BODIES:
        agents.start(kind)
    try:
        yield agents
    finally:
        agents.stop()


def host(fakes, kind):
    return Host("laptop1", "127.0.0.1", fakes.ports[kind])


def test_agent_check_passes_no_bot_with_a_healthy_agent(fakes):
    assert failed_check(host(fakes, "nobot"), TOKEN, 2, bot_optional=True) is None


def test_bot_check_still_fails_no_bot(fakes):
    failure = failed_check(host(fakes, "nobot"), TOKEN, 2, bot_optional=False)
    assert failure == "state: status is 'no_bot', not fresh"


def test_agent_check_needs_agent_ok_even_with_no_bot(fakes):
    failure = failed_check(host(fakes, "sick_nobot"), TOKEN, 2, bot_optional=True)
    assert failure == "health: agent is 'down'"


@pytest.mark.parametrize("kind", ["stale", "invalid", "unreadable"])
def test_agent_check_only_relaxes_no_bot_not_other_bad_statuses(fakes, kind):
    failure = failed_check(host(fakes, kind), TOKEN, 2, bot_optional=True)
    assert failure == f"state: status is {kind!r}, not fresh"


@pytest.mark.parametrize(("kind", "shown"), [("live", "True"), ("nolive", "None")])
def test_agent_check_with_a_running_bot_needs_live_mode_false(fakes, kind, shown):
    failure = failed_check(host(fakes, kind), TOKEN, 2, bot_optional=True)
    assert failure == f"state: live_mode is {shown}, not false"


def test_agent_check_with_a_running_bot_in_dry_run_passes(fakes):
    assert failed_check(host(fakes, "good"), TOKEN, 2, bot_optional=True) is None


def test_agent_check_with_a_wrong_token_fails_even_with_no_bot(fakes):
    failure = failed_check(host(fakes, "nobot"), "wrong", 2, bot_optional=True)
    assert failure == "state: GET /state answered 401"


def test_wait_passes_once_a_restarting_agent_reports_no_bot(fakes):
    fakes.overrides["nobot"] = "sick_nobot"
    timer = threading.Timer(0.5, lambda: fakes.overrides.pop("nobot"))
    timer.start()
    try:
        assert wait_until_checked(host(fakes, "nobot"), TOKEN, 5, 0.1, bot_optional=True) is None
    finally:
        timer.cancel()


def test_wait_without_bot_optional_never_passes_no_bot(fakes):
    failure = wait_until_checked(host(fakes, "nobot"), TOKEN, 0.6, 0.1)
    assert failure == "state: status is 'no_bot', not fresh"


def test_agent_deploy_passes_every_host_when_no_bot_runs_anywhere(tmp_path, fakes, stubs):
    kinds = {name: "nobot" for name in ("laptop1", "laptop2", "laptop3", "laptop4")}
    inv = inventory(tmp_path, fakes.ports, **kinds)
    assert deploy("agent", "d" * 40, inv, "--check-timeout", "3") == 0
    assert summary(stubs()) == [
        ("deploy", "agent_service.yml", "laptop2"),
        ("deploy", "agent_service.yml", "laptop1"),
        ("deploy", "agent_service.yml", "laptop3"),
        ("deploy", "agent_service.yml", "laptop4"),
    ]


@pytest.mark.parametrize("kind", ["stale", "nolive", "sick_nobot"])
def test_agent_deploy_fails_on_the_last_host_and_rolls_back_only_it(
    tmp_path, fakes, stubs, capsys, kind
):
    inv = inventory(tmp_path, fakes.ports, laptop1="nobot", laptop2="nobot", laptop4=kind)
    assert deploy("agent", "d" * 40, inv, "--check-timeout", "1") == 1
    assert summary(stubs()) == [
        ("deploy", "agent_service.yml", "laptop2"),
        ("deploy", "agent_service.yml", "laptop1"),
        ("deploy", "agent_service.yml", "laptop3"),
        ("deploy", "agent_service.yml", "laptop4"),
        ("rollback", "agent_service.yml", "laptop4"),
    ]
    assert "laptop4 failed check" in capsys.readouterr().err


def test_agent_deploy_stops_on_a_last_host_that_turns_live_after_its_deploy(
    tmp_path, fakes, stubs, monkeypatch, capsys
):
    import mlc.deploy.ansible_run as ansible_run

    real = ansible_run.Ansible.deploy

    def deploy_then_go_live(self, kind, name, ref):
        rc = real(self, kind, name, ref)
        if name == "laptop4":
            fakes.overrides["stale"] = "live"
        return rc

    monkeypatch.setattr(ansible_run.Ansible, "deploy", deploy_then_go_live)
    monkeypatch.setattr("mlc.deploy.cli.reported_live_mode", lambda h, t: False)
    inv = inventory(tmp_path, fakes.ports, laptop4="stale")
    assert deploy("agent", "d" * 40, inv, "--check-timeout", "1") == 1
    assert summary(stubs())[-1] == ("rollback", "agent_service.yml", "laptop4")
    assert "laptop4 failed check state: live_mode is True, not false" in capsys.readouterr().err


def test_bot_deploy_still_fails_when_the_last_host_has_no_bot(tmp_path, fakes, stubs, capsys):
    inv = inventory(tmp_path, fakes.ports, laptop4="nobot")
    assert deploy("bot", "v2", inv, "--check-timeout", "1") == 1
    assert summary(stubs())[-2:] == [
        ("start-bot", "laptop4"),
        ("rollback", "bot_release.yml", "laptop4"),
    ]
    assert "laptop4 failed check state: status is 'no_bot', not fresh" in capsys.readouterr().err


@pytest.mark.parametrize("failing", ["laptop2", "laptop4"])
def test_first_install_failed_revert_is_one_clear_error_and_stops(
    tmp_path, fakes, stubs, monkeypatch, capsys, failing
):
    monkeypatch.setenv("STUB_FAIL_ROLLBACK", failing)
    inv = inventory(tmp_path, fakes.ports, **{failing: "stale"})
    assert deploy("agent", "e" * 40, inv, "--check-timeout", "1") == 1
    calls = summary(stubs())
    assert calls[-1] == ("rollback", "agent_service.yml", failing)
    assert [c for c in calls if c[0] == "rollback"] == [calls[-1]]
    out, err = capsys.readouterr()
    errors = [line for line in err.splitlines() if line.strip()]
    assert errors == [
        f"mlc-deploy: {failing} failed check state: status is 'stale', not fresh; "
        "rollback exited 4, so the new release stays installed; stopped"
    ]
    assert f"{failing} passed" not in out


def test_successful_revert_does_not_claim_the_new_release_stays(tmp_path, fakes, stubs, capsys):
    inv = inventory(tmp_path, fakes.ports, laptop2="stale")
    assert deploy("agent", "e" * 40, inv, "--check-timeout", "1") == 1
    err = capsys.readouterr().err
    assert "; rolled back; stopped" in err
    assert "stays installed" not in err
