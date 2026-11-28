import subprocess

import pytest
import tailscale_mirror
import test_tailscale_role as role


class Stop(Exception):
    pass


def started_lab(tmp_path, monkeypatch):
    calls = []

    def sh(*args, check=True, timeout=600):
        calls.append(args)
        if args[:2] == ("docker", "logs"):
            raise Stop
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(role, "sh", sh)
    monkeypatch.setattr(tailscale_mirror, "fill", lambda root, codename: None)
    lab = role.Lab(tmp_path)
    with pytest.raises(Stop):
        lab.start()
    return lab, calls


def test_lab_builds_on_the_host_network_and_sends_the_laptop_to_the_mirror(tmp_path, monkeypatch):
    lab, calls = started_lab(tmp_path, monkeypatch)
    build = next(c for c in calls if c[:2] == ("docker", "build"))
    assert build[build.index("--network") + 1] == "host"
    assert build[build.index("-t") + 1] == role.LAPTOP_IMAGE
    laptop = next(c for c in calls if c[:2] == ("docker", "run") and lab.laptop in c)
    assert laptop[laptop.index("--add-host") + 1] == f"pkgs.tailscale.com:{lab.mirror_ip}"
    assert (
        "docker",
        "cp",
        str(tmp_path / "tls" / "ca.crt"),
        f"{lab.laptop}:{role.LAB_CA}",
    ) in calls
    assert calls.index(laptop) < calls.index(
        ("docker", "cp", str(tmp_path / "tls" / "ca.crt"), f"{lab.laptop}:{role.LAB_CA}")
    )


def test_mirror_files_are_copied_in_not_bind_mounted(tmp_path, monkeypatch):
    lab, calls = started_lab(tmp_path, monkeypatch)
    create = next(c for c in calls if c[:2] == ("docker", "create"))
    assert create[create.index("--name") + 1] == lab.mirror
    assert create[create.index("--ip") + 1] == lab.mirror_ip
    assert create[-4] == lab.mirror_ip
    assert "-v" not in create
    copies = [c for c in calls if c[:2] == ("docker", "cp") and c[-1].startswith(lab.mirror)]
    assert copies == [
        ("docker", "cp", f"{tmp_path / 'mirror'}/.", f"{lab.mirror}:/srv"),
        ("docker", "cp", f"{tmp_path / 'tls'}/.", f"{lab.mirror}:/tls"),
        ("docker", "cp", str(role.TESTS / "tailscale_mirror_serve.py"), f"{lab.mirror}:/serve.py"),
    ]
    start = calls.index(("docker", "start", lab.mirror))
    assert all(calls.index(c) < start for c in copies)
    assert calls.index(create) < calls.index(copies[0])


def test_a_silent_mirror_times_out_with_probe_state_and_log(tmp_path, monkeypatch):
    def sh(*args, check=True, timeout=600):
        if args[:2] == ("docker", "exec"):
            return subprocess.CompletedProcess(args, 1, "", "ConnectionRefusedError: [Errno 111]")
        if args[:2] == ("docker", "inspect"):
            return subprocess.CompletedProcess(args, 0, "exited exit=1 error=\n", "")
        if args[:2] == ("docker", "logs"):
            return subprocess.CompletedProcess(args, 0, "", "FileNotFoundError: /tls/server.crt")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(role, "sh", sh)
    lab = role.Lab(tmp_path)
    with pytest.raises(TimeoutError) as raised:
        lab.wait_for(lab.mirror_answers, seconds=0, explain=lab.mirror_problem)
    message = str(raised.value)
    assert "the repository mirror did not answer" in message
    assert "ConnectionRefusedError: [Errno 111]" in message
    assert "exited exit=1" in message
    assert "FileNotFoundError: /tls/server.crt" in message
