import json
import subprocess
from fnmatch import fnmatch

import pytest
from postman_helpers import AGENTS, PWSH, pr

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

HEAD = "a" * 40


@pytest.fixture
def gate(stack, tmp_path):
    _, _, _, data, _, _, env = stack

    def merge(pull, *extra):
        (data / "prs.json").write_text(json.dumps([pull]))
        return subprocess.run(  # noqa: S603 - fixed argv, stubbed tools
            [PWSH, "-NoProfile", "-File", str(tmp_path / "ci" / "merge-pr.ps1"), "-Pr", "15"]
            + list(extra),
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

    return merge, data


def green(**changes):
    return {**pr(head=HEAD, review="APPROVE", test="PASS"), **changes}


def assert_refused(result, data, why):
    assert result.returncode != 0
    assert f"PR #15 not merged: {why}" in result.stderr
    assert not (data / "merged.txt").exists()
    assert not (data / "deleted.txt").exists()


@pytest.mark.parametrize("test", ["PASS", "SKIPPED"])
def test_green_ci_and_both_verdicts_merge_the_judged_sha(gate, test):
    merge, data = gate
    result = merge(pr(head=HEAD, review="APPROVE", test=test))
    assert result.returncode == 0, result.stderr
    assert (data / "merged.txt").read_text().split() == ["15"]
    assert f"sha={HEAD}" in (data / "merge-args.txt").read_text()
    assert (data / "deleted.txt").read_text().split() == ["claude/issue-13"]


@pytest.mark.parametrize(
    ("conclusion", "colour"),
    [("FAILURE", "red"), ("CANCELLED", "red"), ("", "running"), ("SKIPPED", "none")],
)
def test_ci_that_is_not_green_is_refused(gate, conclusion, colour):
    merge, data = gate
    result = merge(pr(head=HEAD, checks=conclusion, review="APPROVE", test="PASS"))
    assert_refused(result, data, f"CI on {HEAD} is {colour}, not green")


def test_one_red_job_beside_a_green_one_is_refused(gate):
    merge, data = gate
    pull = green()
    pull["statusCheckRollup"].append(
        {"name": "ansible", "workflowName": "CI", "conclusion": "FAILURE"}
    )
    assert_refused(merge(pull), data, f"CI on {HEAD} is red")


def test_green_check_of_another_workflow_is_not_ci(gate):
    merge, data = gate
    pull = green()
    pull["statusCheckRollup"][0]["workflowName"] = "Progress GIF"
    assert_refused(merge(pull), data, f"CI on {HEAD} is none")


@pytest.mark.parametrize(
    ("review", "test", "why"),
    [
        (None, "PASS", f"REVIEW on {HEAD} is missing"),
        ("CHANGES-REQUESTED", "PASS", f"REVIEW on {HEAD} is CHANGES-REQUESTED"),
        ("INFRA", "PASS", f"REVIEW on {HEAD} is INFRA"),
        ("APPROVE", None, f"FUNCTIONAL-TEST on {HEAD} is missing"),
        ("APPROVE", "FAIL", f"FUNCTIONAL-TEST on {HEAD} is FAIL"),
        ("APPROVE", "INFRA", f"FUNCTIONAL-TEST on {HEAD} is INFRA"),
        ("APPROVE", "ERROR", f"FUNCTIONAL-TEST on {HEAD} is INVALID"),
    ],
)
def test_missing_or_bad_verdict_is_refused(gate, review, test, why):
    merge, data = gate
    assert_refused(merge(pr(head=HEAD, review=review, test=test)), data, why)


def test_verdicts_of_an_earlier_head_are_refused(gate):
    merge, data = gate
    pull = green(comments=pr(head="b" * 40, review="APPROVE", test="PASS")["comments"])
    assert_refused(merge(pull), data, f"REVIEW on {HEAD} is missing")


def test_verdicts_from_an_untrusted_author_are_refused(gate):
    merge, data = gate
    pull = green()
    for comment in pull["comments"]:
        comment["user"] = {"login": "Mascotte33"}
    assert_refused(merge(pull), data, f"REVIEW on {HEAD} is missing")


def test_later_changes_requested_overrides_an_approve(gate):
    merge, data = gate
    pull = green()
    pull["comments"].append(
        {
            "createdAt": "2026-11-24T12:00:00Z",
            "body": f"REVIEW: CHANGES-REQUESTED\n<!-- reviewed-sha: {HEAD} -->",
        }
    )
    assert_refused(merge(pull), data, f"REVIEW on {HEAD} is CHANGES-REQUESTED")


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"isDraft": True}, "it is a draft"),
        ({"state": "closed"}, "it is not open"),
        ({"labels": [{"name": "needs-human"}]}, "it is labelled needs-human"),
    ],
)
def test_pr_that_must_not_merge_is_refused(gate, changes, why):
    merge, data = gate
    assert_refused(merge(green(**changes)), data, why)


def test_head_other_than_the_expected_one_is_refused(gate):
    merge, data = gate
    assert_refused(merge(green(), "-Head", "b" * 40), data, "the head moved")


@pytest.mark.parametrize("flag", ["gh-down", "checks-down", "comments-down"])
def test_a_failed_github_read_is_refused(gate, flag):
    merge, data = gate
    (data / flag).write_text("")
    result = merge(green())
    assert result.returncode != 0 and "not merged" in result.stderr
    assert not (data / "merged.txt").exists()


def test_a_merge_github_refuses_exits_nonzero_and_keeps_the_branch(gate):
    merge, data = gate
    (data / "merge-fails").write_text("")
    assert_refused(merge(green()), data, "GitHub refused the merge")


def test_postman_merges_only_through_the_script(stack, tmp_path):
    run, _, _, data, *_ = stack
    (tmp_path / "ci" / "merge-pr.ps1").write_text(
        f'param($Pr, $Head)\nAdd-Content "{data}/asked.txt" "$Pr $Head"\nexit 1\n'
    )
    run([green()])
    assert (data / "asked.txt").read_text().split() == ["15", HEAD]
    assert not (data / "merged.txt").exists()
    assert not (data / "deleted.txt").exists()


def test_no_other_agent_script_calls_the_merge_api():
    for script in AGENTS.glob("*.ps1"):
        text = script.read_text(encoding="utf-8")
        assert "/merge" not in text.replace("ci/merge-pr.ps1", ""), script.name
        assert "pr merge" not in text, script.name


@pytest.mark.parametrize(
    "command",
    [
        "pwsh scripts/ci/merge-pr.ps1 -Pr 181",
        "pwsh -NoProfile -File scripts/ci/merge-pr.ps1 -Pr 181",
        "powershell.exe -File scripts/ci/merge-pr.ps1 -Pr 181",
        "./scripts/ci/merge-pr.ps1 -Pr 181",
    ],
)
def test_builders_cannot_run_the_merge_script(command):
    deny = json.loads((AGENTS / "builder-settings.json").read_text())["permissions"]["deny"]
    patterns = [d[5:-1] for d in deny if d.startswith("Bash(") and "merge-pr" in d]
    assert any(fnmatch(command, p) for p in patterns)
