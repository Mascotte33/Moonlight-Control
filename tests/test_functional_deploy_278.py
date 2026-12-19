import pytest
from test_deploy_cli import TOKEN, agents, deploy, inventory, stubs, summary

import mlc.deploy.ansible_run as ansible_run
import mlc.deploy.cli as cli
from mlc.deploy.cli import run

__all__ = ["agents", "stubs"]


@pytest.mark.parametrize("ref", ["main", "v1.2.0", "a" * 12, "A" * 40, "a" * 41])
def test_agent_ref_the_role_refuses_runs_no_playbook_and_no_rollback(tmp_path, agents, stubs, ref):
    try:
        code = deploy("agent", ref, inventory(tmp_path, agents))
    except SystemExit as exc:
        code = exc.code
    assert code != 0
    assert stubs() == []


def test_live_mode_on_an_already_deployed_host_stops_the_rollout(
    tmp_path, agents, stubs, monkeypatch, capsys
):
    deployed = []
    real_deploy = ansible_run.Ansible.deploy

    def record(self, kind, host, ref):
        deployed.append(host)
        return real_deploy(self, kind, host, ref)

    def canary_live_once_deployed(host, token, timeout=3.0):
        return host.name == "laptop2" and "laptop2" in deployed

    monkeypatch.setattr(ansible_run.Ansible, "deploy", record)
    monkeypatch.setattr(cli, "reported_live_mode", canary_live_once_deployed)
    monkeypatch.setattr(cli, "wait_until_checked", lambda host, token, timeout, **_: None)
    assert deploy("agent", "e" * 40, inventory(tmp_path, agents)) == 1
    assert summary(stubs()) == [("deploy", "agent_service.yml", "laptop2")]
    assert "laptop2 reports live_mode true" in capsys.readouterr().err


def test_rollback_failing_on_one_host_still_rolls_back_the_others(
    tmp_path, agents, stubs, monkeypatch, capsys
):
    done = []

    def rollback(self, kind, host):
        done.append(host)
        return 5 if host == "laptop1" else 0

    monkeypatch.setattr(ansible_run.Ansible, "rollback", rollback)
    assert run(["rollback", "bot", "--inventory", str(inventory(tmp_path, agents))]) == 1
    assert done == ["laptop2", "laptop1", "laptop3", "laptop4"]
    err = capsys.readouterr().err
    assert "rollback failed on laptop1" in err
    assert "laptop2" not in err.split("rollback failed on", 1)[1]


def test_token_is_never_printed_or_passed_to_ansible(tmp_path, agents, stubs, capsys):
    inv = inventory(tmp_path, agents, laptop3="nobot")
    assert deploy("bot", "v9", inv, "--check-timeout", "1") == 1
    assert run(["rollback", "bot", "--inventory", str(inv)]) == 0
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err
    assert stubs()
    assert not any(TOKEN in arg for call in stubs() for arg in call)


def test_unreachable_host_is_not_counted_live_and_fails_its_own_check(
    tmp_path, agents, stubs, capsys
):
    inv = inventory(tmp_path, agents, laptop1="dead")
    assert deploy("agent", "f" * 40, inv, "--check-timeout", "1") == 1
    assert summary(stubs()) == [
        ("deploy", "agent_service.yml", "laptop2"),
        ("deploy", "agent_service.yml", "laptop1"),
        ("rollback", "agent_service.yml", "laptop1"),
    ]
    out = capsys.readouterr()
    assert "laptop1: could not read live_mode from /state" in out.out
    assert "laptop1 failed check health" in out.err


@pytest.mark.parametrize("ref", ["a" * 40 + "\n", " " + "a" * 40, "g" * 40, "a" * 39])
def test_agent_ref_that_is_not_a_bare_lowercase_sha_exits_2_before_any_call(
    tmp_path, agents, stubs, ref, capsys
):
    with pytest.raises(SystemExit) as exc:
        deploy("agent", ref, inventory(tmp_path, agents))
    assert exc.value.code == 2
    assert "40-character lowercase commit sha" in capsys.readouterr().err
    assert stubs() == []


def test_bot_ref_is_still_a_release_tag_not_a_sha(tmp_path, agents, stubs):
    assert deploy("bot", "v1.2.0", inventory(tmp_path, agents)) == 0
    assert [c for c in summary(stubs()) if c[0] == "deploy"][0] == (
        "deploy",
        "bot_release.yml",
        "laptop2",
    )


def test_live_mode_on_a_host_not_yet_deployed_stops_before_the_next_host(
    tmp_path, agents, stubs, monkeypatch, capsys
):
    deployed = []
    real_deploy = ansible_run.Ansible.deploy

    def record(self, kind, host, ref):
        deployed.append(host)
        return real_deploy(self, kind, host, ref)

    def last_host_live_after_canary(host, token, timeout=3.0):
        return host.name == "laptop4" and "laptop2" in deployed

    monkeypatch.setattr(ansible_run.Ansible, "deploy", record)
    monkeypatch.setattr(cli, "reported_live_mode", last_host_live_after_canary)
    monkeypatch.setattr(cli, "wait_until_checked", lambda host, token, timeout, **_: None)
    assert deploy("agent", "c" * 40, inventory(tmp_path, agents)) == 1
    assert summary(stubs()) == [("deploy", "agent_service.yml", "laptop2")]
    assert "refusing to deploy: laptop4 reports live_mode true" in capsys.readouterr().err
