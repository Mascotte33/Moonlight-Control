import datetime
import json
import subprocess

import tailscale_lab_janitor as janitor
import test_tailscale_role as role

NOW = datetime.datetime(2026, 11, 26, 15, 0, tzinfo=datetime.UTC)
OLD = "2026-11-26T13:40:01.123456789Z"
FRESH = "2026-11-26T14:30:00.5Z"

CONTAINERS = {
    "a1": {"Name": "/mlc-laptop-2c6e2b8c", "Created": OLD},
    "a2": {"Name": "/mlc-ts-mirror-2c6e2b8c", "Created": OLD},
    "a3": {"Name": "/mlc-headscale-11112222", "Created": FRESH},
    "a4": {"Name": "/gierka_local-db-1", "Created": OLD},
    "a5": {"Name": "/mlc-ansible-target", "Created": OLD},
    "a6": {"Name": "/mlc-laptop-notalab", "Created": OLD},
}
NETWORKS = {
    "n1": {"Name": "mlc-ts-2c6e2b8c", "Created": OLD},
    "n2": {"Name": "mlc-ts-11112222", "Created": FRESH},
    "n3": {"Name": "bridge", "Created": OLD},
}


def fake_docker(calls):
    def sh(*args, check=True, timeout=600):
        calls.append(args)
        table = CONTAINERS if args[1] == "container" else NETWORKS
        if args[2] == "ls":
            return subprocess.CompletedProcess(args, 0, "\n".join(table) + "\n", "")
        if args[2] == "inspect":
            return subprocess.CompletedProcess(
                args, 0, json.dumps([table[i] for i in args[3:]]), ""
            )
        return subprocess.CompletedProcess(args, 0, "", "")

    return sh


def test_only_lab_leftovers_older_than_an_hour_are_removed():
    calls = []
    removed = janitor.remove_stale_labs(fake_docker(calls), NOW)
    assert removed == ["mlc-laptop-2c6e2b8c", "mlc-ts-mirror-2c6e2b8c", "mlc-ts-2c6e2b8c"]
    assert ("docker", "unpause", "mlc-ts-mirror-2c6e2b8c") in calls
    assert ("docker", "rm", "-f", "mlc-laptop-2c6e2b8c", "mlc-ts-mirror-2c6e2b8c") in calls
    assert ("docker", "network", "rm", "mlc-ts-2c6e2b8c") in calls
    rm_index = calls.index(("docker", "rm", "-f", "mlc-laptop-2c6e2b8c", "mlc-ts-mirror-2c6e2b8c"))
    assert rm_index < calls.index(("docker", "network", "rm", "mlc-ts-2c6e2b8c"))


def test_nothing_to_remove_runs_no_rm():
    calls = []
    fresh = fake_docker(calls)
    assert janitor.remove_stale_labs(fresh, NOW - datetime.timedelta(hours=2)) == []
    assert not any("rm" in c for c in calls)


def test_the_lab_sweeps_leftovers_before_it_creates_anything(tmp_path, monkeypatch):
    order = []
    monkeypatch.setattr(janitor, "remove_stale_labs", lambda sh: order.append("sweep") or [])

    class Stop(Exception):
        pass

    def sh(*args, check=True, timeout=600):
        order.append(args[1])
        raise Stop

    monkeypatch.setattr(role, "sh", sh)
    try:
        role.Lab(tmp_path).start()
    except Stop:
        pass
    assert order[:2] == ["sweep", "build"]
