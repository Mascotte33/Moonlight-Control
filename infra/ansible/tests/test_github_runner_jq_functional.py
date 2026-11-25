import json
import re
import shutil
import subprocess
from pathlib import Path

import jinja2
import pytest
import yaml

ANSIBLE = Path(__file__).resolve().parents[1]
REPO = ANSIBLE.parents[1]
ROLE = ANSIBLE / "roles" / "github_runner"
TESTS = ANSIBLE / "tests"
PR_GATE = REPO / "scripts" / "ci" / "pr-gate.sh"
CONVERGE = REPO / "scripts" / "ci" / "ansible-converge.sh"


def load(path: Path):
    return yaml.safe_load(path.read_text())


def pr_gate_risk_filter() -> str:
    match = re.search(r"risk=\$\(jq -r '([^']+)'", PR_GATE.read_text())
    assert match, "pr-gate.sh no longer computes risk with jq"
    return match.group(1)


def verify_task() -> dict:
    (play,) = load(TESTS / "github-runner-verify.yml")
    (task,) = [t for t in play["tasks"] if "ansible.builtin.shell" in t]
    return task


def test_site_installs_the_runner_role_on_every_worker():
    imports = [p["ansible.builtin.import_playbook"] for p in load(ANSIBLE / "site.yml")]
    assert "github_runner.yml" in imports
    (play,) = load(ANSIBLE / "github_runner.yml")
    assert play["hosts"] == "laptops"
    assert play["become"] is True
    assert [r["role"] for r in play["roles"]] == ["github_runner"]


def test_jq_and_ca_certificates_are_listed_once():
    packages = load(ROLE / "defaults" / "main.yml")["github_runner_packages"]
    assert packages.count("jq") == 1
    assert packages.count("ca-certificates") == 1
    assert len(packages) == len(set(packages))


def test_package_install_runs_before_the_runner_download():
    names = [t["name"] for t in load(ROLE / "tasks" / "install.yml")]
    assert names.index("Install runner dependencies") < names.index(
        "Download the pinned runner release"
    )


def test_converge_install_play_uses_the_real_role_files_without_registration():
    (play,) = load(TESTS / "github-runner-install.yml")
    assert play["hosts"] == "laptops"
    used = [t["ansible.builtin.include_role"] for t in play["tasks"]]
    assert used == [
        {"name": "github_runner", "tasks_from": "user.yml"},
        {"name": "github_runner", "tasks_from": "install.yml"},
    ]


def test_verify_play_runs_the_pr_gate_risk_filter_as_the_runner_user():
    task = verify_task()
    assert task["become_user"] == "{{ github_runner_user }}"
    assert task["changed_when"] is False
    assert pr_gate_risk_filter() in task["ansible.builtin.shell"]


@pytest.mark.parametrize(
    ("labels", "want"),
    [([{"name": "safety-critical"}], "high"), ([{"name": "agent-ready"}], "low"), ([], "low")],
)
def test_pr_gate_risk_filter_answers_with_real_jq(labels, want):
    jq = shutil.which("jq")
    if jq is None:
        pytest.fail("jq is missing on this host, which is the bug #58 fixes")
    out = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [jq, "-r", pr_gate_risk_filter()],
        input=json.dumps({"draft": False, "labels": labels}),
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.strip() == want


def test_converge_script_checks_runner_idempotence_and_fails_fast():
    script = CONVERGE.read_text()
    assert "set -euo pipefail" in script
    assert script.count("playbook tests/github-runner-install.yml") == 2
    assert script.count("playbook tests/github-runner-verify.yml") == 1
    assert "FAIL runner second run is not idempotent" in script
    assert "PASS runner install, idempotence and jq" in script


def package_tasks() -> tuple[int, dict, int, dict]:
    (play,) = load(TESTS / "github-runner-verify.yml")
    tasks = play["tasks"]
    facts = next(i for i, t in enumerate(tasks) if "ansible.builtin.package_facts" in t)
    check = next(i for i, t in enumerate(tasks) if t.get("loop") == "{{ github_runner_packages }}")
    return facts, tasks[facts], check, tasks[check]


def render(template: str, **context) -> str:
    return jinja2.Environment(autoescape=True).from_string(template).render(**context)


def evaluate(expression: str, **context) -> bool:
    return render("{{ " + expression + " }}", **context) == "True"


def test_package_facts_reads_apt_before_the_per_package_assert():
    facts, facts_task, check, _ = package_tasks()
    assert facts_task["ansible.builtin.package_facts"]["manager"] == "apt"
    assert facts < check


def test_package_assert_loops_over_the_role_defaults_the_install_uses():
    (play,) = load(TESTS / "github-runner-verify.yml")
    assert "../roles/github_runner/defaults/main.yml" in play["vars_files"]
    install = load(ROLE / "tasks" / "install.yml")
    (apt,) = [t for t in install if "ansible.builtin.apt" in t]
    assert apt["ansible.builtin.apt"]["name"] == "{{ github_runner_packages }}"


@pytest.mark.parametrize("missing", load(ROLE / "defaults" / "main.yml")["github_runner_packages"])
def test_package_assert_fails_when_any_runner_package_is_missing(missing):
    _, _, _, check = package_tasks()
    packages = load(ROLE / "defaults" / "main.yml")["github_runner_packages"]
    installed = {p: [{"version": "1"}] for p in packages if p != missing}
    expression = check["ansible.builtin.assert"]["that"]
    assert not evaluate(expression, item=missing, ansible_facts={"packages": installed})
    for present in installed:
        assert evaluate(expression, item=present, ansible_facts={"packages": installed})
    message = render(check["ansible.builtin.assert"]["fail_msg"], item=missing)
    assert missing in message
