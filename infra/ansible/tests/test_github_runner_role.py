import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

ANSIBLE = Path(__file__).resolve().parents[1]
REPO = ANSIBLE.parents[1]
ROLE = ANSIBLE / "roles" / "github_runner"
BIN = Path(sys.executable).parent
REGISTRATION_TOKEN = re.compile(r"\bA[A-Z0-9]{28}\b")


def defaults() -> dict:
    return yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())


def tasks() -> list[dict]:
    found = []
    for folder in ("tasks", "handlers"):
        for path in sorted((ROLE / folder).glob("*.yml")):
            for task in yaml.safe_load(path.read_text()) or []:
                found.append(task)
                found.extend(task.get("block", []))
    return found


def tracked_files() -> list[Path]:
    out = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [shutil.which("git"), "ls-files", "-z"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [REPO / name for name in out.split("\0") if name]


def test_playbook_passes_syntax_check():
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            str(BIN / "ansible-playbook"),
            "-i",
            "tests/base-inventory.yml",
            "--syntax-check",
            "github_runner.yml",
        ],
        cwd=ANSIBLE,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_playbook_applies_the_role_to_laptops_with_become():
    (play,) = yaml.safe_load((ANSIBLE / "github_runner.yml").read_text())
    assert play["hosts"] == "laptops"
    assert play["become"] is True
    assert {"role": "github_runner"} in play["roles"]


def test_runner_has_the_moonlight_labels_and_an_unprivileged_user():
    values = defaults()
    assert values["github_runner_labels"] == ["self-hosted", "linux", "moonlight"]
    assert values["github_runner_user"] not in {"root", ""}
    assert "sudo" not in values["github_runner_groups"]
    assert values["github_runner_token"] == ""


def test_release_is_pinned_by_version_and_checksum():
    values = defaults()
    assert re.fullmatch(r"\d+\.\d+\.\d+", values["github_runner_version"])
    assert re.fullmatch(r"[0-9a-f]{64}", values["github_runner_sha256"])


def test_runner_packages_include_jq_for_the_pr_gate():
    assert "jq" in defaults()["github_runner_packages"]
    assert re.search(r"\bjq\b", (REPO / "scripts" / "ci" / "pr-gate.sh").read_text())


def test_install_task_installs_every_runner_package():
    (install,) = [t for t in tasks() if t.get("name") == "Install runner dependencies"]
    assert install["ansible.builtin.apt"]["name"] == "{{ github_runner_packages }}"
    assert install["ansible.builtin.apt"]["state"] == "present"


def test_converge_image_keeps_apt_lists_like_a_real_worker():
    dockerfile = (ANSIBLE / "tests" / "base.Dockerfile").read_text()
    assert "/var/lib/apt/lists" not in dockerfile


def test_runner_verify_asserts_every_runner_package_is_installed():
    (play,) = yaml.safe_load((ANSIBLE / "tests" / "github-runner-verify.yml").read_text())
    assert any(t.get("ansible.builtin.package_facts") for t in play["tasks"])
    (check,) = [t for t in play["tasks"] if t.get("loop") == "{{ github_runner_packages }}"]
    assert check["ansible.builtin.assert"]["that"] == "item in ansible_facts.packages"


def test_unit_runs_as_the_runner_user_without_new_privileges():
    unit = (ROLE / "templates" / "actions-runner.service.j2").read_text()
    assert "User={{ github_runner_user }}" in unit
    assert "NoNewPrivileges=true" in unit


def test_every_task_that_touches_the_token_hides_its_output():
    touching = [
        task
        for task in tasks()
        if "token" in yaml.safe_dump({k: v for k, v in task.items() if k != "name"})
        and "block" not in task
        and "ansible.builtin.assert" not in task
    ]
    assert touching
    assert all(task.get("no_log") is True for task in touching)


def test_token_is_fetched_live_on_the_control_node_not_from_vault():
    (fetch,) = [t for t in tasks() if "registration-token" in str(t.get("ansible.builtin.command"))]
    assert fetch["delegate_to"] == "localhost"
    assert fetch["become"] is False
    role_text = "".join(p.read_text() for p in ROLE.rglob("*") if p.is_file())
    assert "vault_github" not in role_text


def test_no_registration_token_is_tracked():
    leaks = [
        str(path.relative_to(REPO))
        for path in tracked_files()
        if path.suffix in {".yml", ".yaml", ".json", ".env", ".cfg", ".ini", ".txt", ".sh"}
        and REGISTRATION_TOKEN.search(path.read_text(errors="ignore"))
    ]
    assert leaks == []


def test_tracked_vault_files_are_encrypted():
    vaults = [p for p in tracked_files() if p.name.startswith("vault") and p.suffix == ".yml"]
    assert all(p.read_text().startswith("$ANSIBLE_VAULT;") for p in vaults)


def test_no_role_file_has_comments():
    for path in ROLE.rglob("*.yml"):
        assert not any(line.lstrip().startswith("#") for line in path.read_text().splitlines())
