import itertools
import subprocess

import pytest
import tailscale_mirror
import test_tailscale_role as role


def lab_without_reach(calls):
    def sh(*args, check=True, timeout=600):
        calls.append(args)
        if args[:2] == ("docker", "logs"):
            return subprocess.CompletedProcess(args, 0, "listening and serving HTTP", "")
        if "is-system-running" in args:
            return subprocess.CompletedProcess(args, 0, "running\n", "")
        if "python3" in args:
            return subprocess.CompletedProcess(args, 1, "", "timed out")
        return subprocess.CompletedProcess(args, 0, "", "")

    return sh


def test_lab_without_a_route_to_headscale_fails_in_a_minute_not_at_tailscale_up(
    tmp_path, monkeypatch
):
    calls = []
    clock = itertools.count(0, 5)
    monkeypatch.setattr(role, "sh", lab_without_reach(calls))
    monkeypatch.setattr(role.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(role.time, "sleep", lambda _: None)
    monkeypatch.setattr(tailscale_mirror, "fill", lambda root, codename: None)
    lab = role.Lab(tmp_path)
    with pytest.raises(TimeoutError, match="cannot reach headscale"):
        lab.start()
    probe = next(c for c in calls if c[:3] == ("docker", "exec", lab.laptop) and "python3" in c)
    assert f"('{lab.headscale_ip}', 8080)" in probe[-1]
    assert not any("users" in c for c in calls)
