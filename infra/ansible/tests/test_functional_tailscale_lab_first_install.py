import subprocess

import tailscale_lab_janitor
import tailscale_mirror
import test_tailscale_role as role


def fully_started_lab(tmp_path, monkeypatch):
    calls = []

    def sh(*args, check=True, timeout=600):
        calls.append(args)
        if args[:2] == ("docker", "logs"):
            return subprocess.CompletedProcess(args, 0, "listening and serving HTTP", "")
        if "is-system-running" in args:
            return subprocess.CompletedProcess(args, 0, "running\n", "")
        if "headscale" in args:
            return subprocess.CompletedProcess(args, 0, "{}", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(role, "sh", sh)
    monkeypatch.setattr(tailscale_mirror, "fill", lambda root, codename: None)
    monkeypatch.setattr(tailscale_lab_janitor, "remove_stale_labs", lambda sh: None)
    lab = role.Lab(tmp_path)
    lab.start()
    return lab, calls


def test_laptop_image_has_no_tailscale_so_the_role_does_a_real_first_install():
    dockerfile = role.LAPTOP_DOCKERFILE.read_text()
    assert "pkgs.tailscale.com" not in dockerfile
    assert "tailscale.list" not in dockerfile
    assert "tailscale-archive-keyring" not in dockerfile
    assert "ubuntu.sources" in dockerfile and "rm -rf" in dockerfile


def test_lab_start_leaves_apt_free_to_refresh_from_the_mirror(tmp_path, monkeypatch):
    lab, calls = fully_started_lab(tmp_path, monkeypatch)
    assert not any("update-success-stamp" in " ".join(c) for c in calls)
    assert ("docker", "exec", lab.laptop, "update-ca-certificates") in calls


def test_lab_trusts_the_ca_before_it_probes_the_mirror_and_before_headscale_users(
    tmp_path, monkeypatch
):
    lab, calls = fully_started_lab(tmp_path, monkeypatch)
    trust = calls.index(("docker", "exec", lab.laptop, "update-ca-certificates"))
    probe = next(
        i
        for i, c in enumerate(calls)
        if c[:3] == ("docker", "exec", lab.laptop) and "-c" in c and "urlopen" in c[-1]
    )
    users = next(i for i, c in enumerate(calls) if "users" in c and "create" in c)
    assert trust < probe < users
