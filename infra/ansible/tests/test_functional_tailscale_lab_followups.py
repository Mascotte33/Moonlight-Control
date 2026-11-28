import datetime
import json
import shutil
import subprocess

import pytest
import tailscale_lab_janitor as janitor
import test_tailscale_role as role

NOW = datetime.datetime(2026, 11, 26, 15, 0, tzinfo=datetime.UTC)


def docker_with(containers, networks=None, inspect_rc=0, calls=None):
    calls = [] if calls is None else calls
    networks = networks or {}

    def sh(*args, check=True, timeout=600):
        calls.append(args)
        table = containers if args[1] == "container" else networks
        if args[2] == "ls":
            return subprocess.CompletedProcess(args, 0, "\n".join(table), "")
        if args[2] == "inspect":
            if inspect_rc:
                return subprocess.CompletedProcess(args, inspect_rc, "", "Error: No such object")
            return subprocess.CompletedProcess(
                args, 0, json.dumps([table[i] for i in args[3:]]), ""
            )
        return subprocess.CompletedProcess(args, 0, "", "")

    return sh, calls


def stamp(age: datetime.timedelta) -> str:
    return (NOW - age).strftime("%Y-%m-%dT%H:%M:%S.%f") + "123Z"


def test_a_lab_exactly_one_hour_old_is_kept_and_one_second_older_is_removed():
    sh, _ = docker_with(
        {
            "c1": {"Name": "/mlc-laptop-aaaaaaaa", "Created": stamp(datetime.timedelta(hours=1))},
            "c2": {
                "Name": "/mlc-laptop-bbbbbbbb",
                "Created": stamp(datetime.timedelta(hours=1, seconds=1)),
            },
        }
    )
    assert janitor.remove_stale_labs(sh, NOW) == ["mlc-laptop-bbbbbbbb"]


@pytest.mark.parametrize(
    "name",
    [
        "/mlc-laptop-ABCDEF12",
        "/mlc-laptop-abcdef1",
        "/mlc-laptop-abcdef123",
        "/xmlc-laptop-abcdef12",
        "/mlc-agent-abcdef12",
        "/mlc-ts-mirror-abcdef12-old",
    ],
)
def test_names_that_only_look_like_a_lab_are_never_touched(name):
    sh, calls = docker_with({"c1": {"Name": name, "Created": stamp(datetime.timedelta(days=3))}})
    assert janitor.remove_stale_labs(sh, NOW) == []
    assert not any(c[1] in ("rm", "unpause") for c in calls)


def test_a_failing_docker_inspect_does_not_break_the_lab_start():
    sh, calls = docker_with({"c1": {}}, {"n1": {}}, inspect_rc=1)
    assert janitor.remove_stale_labs(sh, NOW) == []
    assert not any(c[1] in ("rm", "unpause") or c[1:3] == ("network", "rm") for c in calls)


def test_no_docker_objects_means_no_inspect_call():
    sh, calls = docker_with({}, {})
    assert janitor.remove_stale_labs(sh, NOW) == []
    assert all(c[2] == "ls" for c in calls)


def test_a_paused_leftover_is_unpaused_before_it_is_removed_and_networks_after():
    old = stamp(datetime.timedelta(hours=2))
    sh, calls = docker_with(
        {"c1": {"Name": "/mlc-ts-mirror-0123abcd", "Created": old}},
        {"n1": {"Name": "mlc-ts-0123abcd", "Created": old}},
    )
    janitor.remove_stale_labs(sh, NOW)
    unpause = calls.index(("docker", "unpause", "mlc-ts-mirror-0123abcd"))
    rm = calls.index(("docker", "rm", "-f", "mlc-ts-mirror-0123abcd"))
    net = calls.index(("docker", "network", "rm", "mlc-ts-0123abcd"))
    assert unpause < rm < net


def test_the_sweep_lists_stopped_containers_too():
    sh, calls = docker_with({}, {})
    janitor.remove_stale_labs(sh, NOW)
    assert ("docker", "container", "ls", "-aq") in calls
    assert ("docker", "network", "ls", "-q") in calls


def test_real_docker_timestamps_parse():
    real = role.sh("docker", "network", "inspect", "bridge", check=False)
    if real.returncode != 0 or shutil.which("docker") is None:
        pytest.skip("no docker daemon")
    created = janitor.created(json.loads(real.stdout)[0]["Created"])
    assert created.tzinfo is not None


@pytest.fixture(scope="module")
def joined_lab(tmp_path_factory):
    if shutil.which("docker") is None or role.sh("docker", "info", check=False).returncode:
        pytest.skip("no docker daemon")
    lab = role.Lab(tmp_path_factory.mktemp("tailscale-followups"))
    try:
        lab.start()
        yield lab
    finally:
        lab.stop()


def test_failure_diagnostics_never_contain_the_auth_key(joined_lab):
    key = joined_lab.auth_key("tag:moonlight")
    result = joined_lab.play(tailscale_authkey=key)
    assert result.returncode == 0, result.stdout + result.stderr
    text = joined_lab.diagnostics() + joined_lab.mirror_problem()
    assert "tailscaled journal" in text
    assert "headscale log" in text
    assert key not in text
    assert key.split("-")[-1] not in text
