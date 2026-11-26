import subprocess

import pytest
import tailscale_mirror
import test_tailscale_role as role


class Stop(Exception):
    pass


def test_lab_builds_on_the_host_network_and_sends_the_laptop_to_the_mirror(tmp_path, monkeypatch):
    calls = []

    def sh(*args, check=True, timeout=600):
        calls.append(args)
        if args[:2] == ("docker", "run") and "--privileged" in args:
            raise Stop
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(role, "sh", sh)
    monkeypatch.setattr(tailscale_mirror, "fill", lambda root, codename: None)
    lab = role.Lab(tmp_path)
    with pytest.raises(Stop):
        lab.start()
    build = next(c for c in calls if c[:2] == ("docker", "build"))
    assert build[build.index("--network") + 1] == "host"
    assert build[build.index("-t") + 1] == role.LAPTOP_IMAGE
    laptop = calls[-1]
    assert laptop[laptop.index("--add-host") + 1] == f"pkgs.tailscale.com:{lab.mirror_ip}"
    assert f"{tmp_path / 'tls' / 'ca.crt'}:{role.LAB_CA}:ro" in laptop
    mirror = next(c for c in calls if c[:2] == ("docker", "run") and lab.mirror in c)
    assert mirror[mirror.index("--ip") + 1] == lab.mirror_ip
    assert mirror[-4] == lab.mirror_ip
    assert "0.0.0.0" not in mirror  # noqa: S104 - asserts the mirror never binds all interfaces
