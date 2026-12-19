import re
from pathlib import Path

WORKFLOWS = sorted((Path(__file__).resolve().parents[1] / ".github" / "workflows").glob("*.yml"))


def self_hosted_capable(text):
    return "self-hosted" in text or "vars.CI_RUNNER" in text


def action_refs(text):
    return re.findall(r"(?m)^\s*(?:-\s+)?uses:\s*([^\s#]+)", text)


def test_every_action_on_a_self_hosted_capable_workflow_is_pinned_to_a_commit_sha():
    loose = []
    for wf in WORKFLOWS:
        text = wf.read_text()
        if not self_hosted_capable(text):
            continue
        for ref in action_refs(text):
            if ref.startswith("./"):
                continue
            if not re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref):
                loose.append(f"{wf.name}: {ref}")
    assert not loose


def test_fork_pull_requests_never_reach_the_local_runner():
    for wf in WORKFLOWS:
        for line in wf.read_text().splitlines():
            if "vars.CI_RUNNER" in line:
                assert "fork != true && vars.CI_RUNNER" in line, f"{wf.name}: {line.strip()}"


def test_a_statuses_permission_is_not_read_as_an_action():
    text = "permissions:\n  statuses: write\nsteps:\n  - uses: actions/checkout@v4\n"
    text += "    with:\n      uses: x\n"
    assert action_refs(text) == ["actions/checkout@v4", "x"]
