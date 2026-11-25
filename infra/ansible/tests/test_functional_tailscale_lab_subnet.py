import ipaddress
import subprocess

import pytest
import test_tailscale_role as role

OLD_IP = "172.30.77.10"


class Stop(Exception):
    pass


def fake_docker(free_after: int, calls: list):
    attempts = {"n": 0}

    def sh(*args, check=True, timeout=600):
        calls.append(args)
        if args[:3] == ("docker", "network", "create"):
            attempts["n"] += 1
            if attempts["n"] > free_after:
                return subprocess.CompletedProcess(args, 0, "", "")
            return subprocess.CompletedProcess(args, 1, "", f"Pool overlaps {attempts['n']}")
        if args[:2] == ("docker", "run"):
            raise Stop
        return subprocess.CompletedProcess(args, 0, "", "")

    return sh


def subnets(calls):
    return [c[c.index("--subnet") + 1] for c in calls if c[:3] == ("docker", "network", "create")]


def test_a_taken_subnet_makes_the_lab_try_another_and_use_it_everywhere(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(role, "sh", fake_docker(free_after=1, calls=calls))
    lab = role.Lab(tmp_path)
    with pytest.raises(Stop):
        lab.start()
    tried = subnets(calls)
    assert len(tried) == 2
    assert tried[0] != tried[1]
    chosen = ipaddress.ip_network(tried[1])
    assert ipaddress.ip_address(lab.headscale_ip) in chosen
    config = (tmp_path / "headscale.yaml").read_text()
    assert OLD_IP not in config
    assert config.count(lab.headscale_ip) == 3
    run = next(c for c in calls if c[:2] == ("docker", "run"))
    assert run[run.index("--ip") + 1] == lab.headscale_ip
    assert f"{tmp_path / 'headscale.yaml'}:/etc/headscale/config.yaml:ro" in run


def test_every_subnet_taken_raises_with_docker_error_after_twenty_distinct_tries(
    tmp_path, monkeypatch
):
    calls = []
    monkeypatch.setattr(role, "sh", fake_docker(free_after=10**6, calls=calls))
    lab = role.Lab(tmp_path)
    with pytest.raises(RuntimeError, match="Pool overlaps 20"):
        lab.start()
    tried = subnets(calls)
    assert len(tried) == 20
    assert len(set(tried)) == 20
    for subnet in tried:
        net = ipaddress.ip_network(subnet)
        assert net.prefixlen == 24
        assert net.subnet_of(ipaddress.ip_network("172.30.0.0/16"))
        assert 16 <= int(str(net.network_address).split(".")[2]) < 250
    assert not any(c[:2] == ("docker", "run") for c in calls)
