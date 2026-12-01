import json
import re
import shutil
import subprocess

import pytest
from test_functional_postman import AGENTS, PWSH, pr
from test_functional_postman import stack as postman_stack

stack = postman_stack

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


def db(state):
    f = state / "postman.json"
    return json.loads(f.read_text()) if f.exists() else {}


def test_red_pr_with_a_pending_check_behind_main_is_updated_not_climbed(stack):
    run, started, inbox, data, *_ = stack
    p = pr(head="p1", checks="FAILURE")
    p["statusCheckRollup"].append({"name": "slow", "conclusion": None})
    run([p], annotations_txt="2")
    assert (data / "updated.txt").read_text().split() == ["15"]
    assert started() == []
    assert inbox() == []


def test_failed_update_climbs_exactly_one_rung_and_records_both_heads(stack):
    run, started, inbox, data, _, state, _ = stack
    (data / "update-fails").write_text("")
    run([pr(head="f1", checks="FAILURE")], annotations_txt="3")
    assert started() == ["13 1"]
    s = db(state)["issues"]["13"]
    assert s["rung"] == 1 and s["updatedHead"] == "f1" and s["handledHead"] == "f1"
    run([pr(head="f1", checks="FAILURE")], annotations_txt="3")
    assert started() == ["13 1"]
    assert (data / "updated.txt").exists() is False


@pytest.mark.parametrize("compare", ["", "not json\nerror", "-1"])
def test_unreadable_behind_count_ends_the_loop_with_one_fix_round(stack, compare):
    run, started, _, data, *_ = stack
    run([pr(head="c1", checks="FAILURE")], annotations_txt=compare)
    assert not (data / "updated.txt").exists()
    assert started() == ["13 1"]


@pytest.mark.parametrize(
    "rollup",
    [
        [{"name": "python", "conclusion": "STARTUP_FAILURE"}],
        [{"name": "python", "conclusion": "STALE"}],
        [{"name": "lint", "conclusion": "CANCELLED"}, {"name": "python", "conclusion": "SUCCESS"}],
        [{"name": "python", "conclusion": "ACTION_REQUIRED"}],
    ],
)
def test_newly_red_conclusions_reach_a_fix_round(stack, rollup):
    run, started, inbox, *_ = stack
    p = pr(head="s1")
    p["statusCheckRollup"] = rollup
    run([p], annotations_txt="0")
    assert started() == ["13 1"]
    assert inbox() == []


def test_lead_branch_with_startup_failure_goes_to_the_inbox_once(stack):
    run, started, inbox, *_ = stack
    p = pr(head="l1", branch="lead/tidy")
    p["statusCheckRollup"] = [{"name": "python", "conclusion": "STARTUP_FAILURE"}]
    run([p], annotations_txt="0")
    run([p], annotations_txt="0")
    assert started() == []
    msgs = inbox()
    assert len(msgs) == 1
    assert msgs[0].startswith("postman | PR #15 | FAILED | CI red; your branch, fix it yourself")


def test_merged_green_pr_leaves_no_issue_state(stack):
    run, started, inbox, data, _, state, _ = stack
    run([pr(review="APPROVE", test="PASS")])
    assert (data / "merged.txt").read_text().split() == ["15"]
    assert "13" not in (db(state).get("issues") or {})
    assert started() == []


def test_failed_merge_creates_no_state_and_no_fix_round(stack):
    run, started, inbox, data, _, state, _ = stack
    (data / "merge-fails").write_text("")
    run([pr(review="APPROVE", test="PASS")])
    assert "13" not in (db(state).get("issues") or {})
    assert started() == []
    assert inbox() == []


def test_pending_check_on_a_judged_pr_waits_without_update_merge_or_climb(stack):
    run, started, inbox, data, *_ = stack
    p = pr(head="w1", review="APPROVE", test="PASS")
    p["statusCheckRollup"].append({"name": "slow", "conclusion": None})
    run([p], annotations_txt="5")
    assert not (data / "updated.txt").exists()
    assert not (data / "merged.txt").exists()
    assert started() == []


def test_second_crash_at_rung_two_asks_the_lead_to_split(stack):
    run, started, inbox, _, _, state, _ = stack
    run([], exits_txt="13 1\n")
    run([], exits_txt="13 1\n")
    run([], exits_txt="13 1\n")
    run([], exits_txt="13 1\n")
    assert started() == ["13 0", "13 1", "13 1", "13 2"]
    assert db(state)["issues"]["13"]["rung"] == 2
    run([], exits_txt="13 1\n")
    assert started() == ["13 0", "13 1", "13 1", "13 2", "13 2"]
    run([], exits_txt="13 1\n")
    run([], exits_txt="13 1\n")
    msgs = [m for m in inbox() if "rung 3" in m]
    assert len(msgs) == 1
    assert msgs[0].startswith(
        "postman | issue #13 | FAILED | builder crashed twice (exit 1); rung 3"
    )
    assert db(state)["issues"]["13"]["rung"] == 3


def test_failed_exit_cleanup_rolls_back_policy_state_changes(stack):
    run, started, _, data, _, state, _ = stack
    (data / "rm-fail").write_text("")
    run([], code=1, exits_txt="13 1\n")
    assert started() == []
    assert (db(state).get("issues") or {}).get("13", {}).get("crashes", 0) == 0


PANEL_CASES = [
    ([], "none"),
    ([{"status": "COMPLETED", "conclusion": "CANCELLED"}], "red"),
    ([{"status": "COMPLETED", "conclusion": "STARTUP_FAILURE"}], "red"),
    (
        [
            {"status": "COMPLETED", "conclusion": "SUCCESS"},
            {"status": "COMPLETED", "conclusion": "SKIPPED"},
        ],
        "green",
    ),
    ([{"status": "IN_PROGRESS", "conclusion": ""}], "running"),
    (
        [{"status": "QUEUED", "conclusion": ""}, {"status": "COMPLETED", "conclusion": "SUCCESS"}],
        "running",
    ),
    (
        [{"status": "COMPLETED", "conclusion": "FAILURE"}, {"status": "QUEUED", "conclusion": ""}],
        "red",
    ),
]


@pytest.fixture
def panel_card(tmp_path):
    text = (AGENTS / "write-panel.ps1").read_text()
    m = re.search(r"^function ConvertTo-PrCard\(\$pr\) \{.*?^\}", text, re.S | re.M)
    assert m, "ConvertTo-PrCard not found in write-panel.ps1"
    shutil.copy(AGENTS / "ci-colour.ps1", tmp_path / "ci-colour.ps1")
    script = tmp_path / "card.ps1"
    script.write_text(
        "param($Json)\n"
        + m.group(0)
        + "\n$pr = [pscustomobject]@{ number = 1; title = 't'; url = 'u'; isDraft = $false;"
        " statusCheckRollup = @($Json | ConvertFrom-Json | ForEach-Object { $_ }) }\n"
        "(ConvertTo-PrCard $pr).ci\n"
    )

    def card(rollup):
        out = subprocess.run(  # noqa: S603 - fixed pwsh argv on a copied script
            [
                PWSH,
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(script),
                "-Json",
                json.dumps(rollup),
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert out.returncode == 0, out.stderr
        return out.stdout.strip()

    return card


@pytest.mark.parametrize("rollup, expected", PANEL_CASES)
def test_panel_card_ci_colour_uses_the_shared_rule(panel_card, rollup, expected):
    assert panel_card(rollup) == expected
