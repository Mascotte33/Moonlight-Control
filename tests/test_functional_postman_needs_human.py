import json
import subprocess
from pathlib import Path

import pytest
from postman_helpers import (
    AGENTS,
    LATER,
    PWSH,
    not_stalled,
    pr,
)

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


def test_needs_human_pr_is_not_merged(stack):
    run, _, _, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["labels"] = [{"name": "needs-human"}]
    run([p])
    assert not (data / "merged.txt").exists()


def test_needs_human_tells_lead_and_owner_once_per_labelling(stack):
    run, _, inbox, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["labels"] = [{"name": "needs-human"}]
    p["comments"].append(
        {"createdAt": LATER, "body": "needs-human: Lead: edit .claude/settings.json\nmore"}
    )
    held = [{"number": 29, "title": "Two disagreements", "url": "i29"}]
    run([p], issues_json=json.dumps(held))
    run([p])
    toasts = (data / "toasts.txt").read_text().splitlines()
    assert toasts == [
        "Moonlight Control needs you: PR #15 | needs-human: Lead: edit .claude/settings.json | https://example.test/pull/15",
        "Moonlight Control needs you: issue #29 | Two disagreements | i29",
    ]
    asked = [m.split(" | ")[1:3] for m in inbox()]
    assert asked == [["PR #15", "NEEDS-HUMAN"], ["issue #29", "NEEDS-HUMAN"]]
    run([pr(review="APPROVE")], issues_json="[]")
    run([p])
    assert len((data / "toasts.txt").read_text().splitlines()) == 3


def test_needs_human_not_repeated_when_issue_list_fails(stack):
    run, _, _, data, *_ = stack
    p = pr()
    p["labels"] = [{"name": "needs-human"}]
    run([p])
    (data / "issues.json").write_text("")
    run([p])
    assert len((data / "toasts.txt").read_text().splitlines()) == 1


def test_safety_critical_green_pr_merges_like_any_other(stack):
    run, _, _, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["labels"] = [{"name": "safety-critical"}]
    run([p])
    assert (data / "merged.txt").read_text().split() == ["15"]


def test_needs_human_not_repeated_when_gh_issue_list_exits_nonzero(stack):
    run, _, inbox, data, _, _, env = stack
    gh = Path(env["PATH"].split(":")[0]) / "gh"
    gh.write_text(
        gh.read_text().replace(
            f'"issue list") [ -e "{data}/gh-down" ]',
            f'"issue list") [ -e "{data}/issues-down" ]',
        )
    )
    p = pr()
    p["labels"] = [{"name": "needs-human"}]
    held = [{"number": 29, "title": "Two disagreements", "url": "i29"}]
    run([p], issues_json=json.dumps(held))
    (data / "issues-down").write_text("")
    run([p])
    (data / "issues-down").unlink()
    run([p], issues_json=json.dumps(held))
    assert len((data / "toasts.txt").read_text().splitlines()) == 2
    assert len([m for m in not_stalled(inbox()) if "| board |" not in m]) == 2


def test_notify_user_unicode_quote_in_title_is_data_not_code(tmp_path):
    script = AGENTS / "notify-user.ps1"
    probe = (
        "function Start-Process { param($f, $WindowStyle, $ArgumentList)"
        " $e = $ArgumentList[-1];"
        " $c = [Text.Encoding]::Unicode.GetString([Convert]::FromBase64String($e));"
        " $c = $c.Replace('Add-Type -AssemblyName PresentationFramework',"
        " 'Write-Output \"T=$Title\"; return');"
        " Invoke-Expression $c };"
        f" & '{script}' -Title \"x\u2019; Write-Output INJECTED; \u2019\" -Text t -Url https://github.com/a"
    )
    out = subprocess.run(  # noqa: S603 - fixed argv
        [PWSH, "-NoProfile", "-Command", probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    ).stdout
    assert "INJECTED" not in out.replace("; Write-Output INJECTED; ", "")
    assert "T=x\u2019; Write-Output INJECTED; \u2019" in out


def test_owner_answer_on_needs_human_issue_tells_lead_once(stack):
    run, _, inbox, data, *_ = stack
    held = json.dumps([{"number": 29, "title": "Two disagreements", "url": "i29"}])
    answers = data / "comments-29.json"

    def comment(i, assoc, body):
        return {"id": i, "author_association": assoc, "body": body, "html_url": f"c{i}"}

    answers.write_text(json.dumps([[comment(1, "OWNER", "old question")]]))
    run([], issues_json=held)
    answers.write_text(
        json.dumps(
            [
                [
                    comment(1, "OWNER", "old question"),
                    comment(2, "OWNER", "ok | go\nmore"),
                    comment(3, "CONTRIBUTOR", "me too"),
                ]
            ]
        )
    )
    run([])
    run([])
    answered = [m for m in inbox() if "| ANSWERED |" in m]
    assert answered == ["owner | issue #29 | ANSWERED | ok / go | c2"]
    graphql = data / "graphql.txt"
    assert not graphql.exists(), graphql.read_text()


def _c(i, assoc, body, url=None):
    row = {"id": i, "author_association": assoc, "body": body}
    if url:
        row["html_url"] = url
    return row


def test_owner_answers_on_two_items_with_malformed_rows_still_arrive(stack):
    run, _, inbox, data, *_ = stack
    p = pr()
    p["labels"] = [{"name": "needs-human"}]
    held = json.dumps([{"number": 29, "title": "t", "url": "i29"}])
    (data / "comments-15.json").write_text(json.dumps([[_c(1, "OWNER", "q")]]))
    (data / "comments-29.json").write_text(json.dumps([[_c(1, "OWNER", "q")]]))
    run([p], issues_json=held)
    (data / "comments-15.json").write_text(
        json.dumps([[_c(1, "OWNER", "q"), {"body": "no id"}, _c(5, "OWNER", "")]])
    )
    (data / "comments-29.json").write_text(
        json.dumps([[_c(1, "OWNER", "q"), _c(7, "OWNER", "x" * 300, "c7")]])
    )
    run([p])
    run([p])
    answered = sorted(m for m in inbox() if "| ANSWERED |" in m)
    assert len(answered) == 2
    assert answered[0].startswith("owner | PR #15 | ANSWERED |")
    assert answered[1] == f"owner | issue #29 | ANSWERED | {'x' * 200} | c7"


def test_existing_owner_comment_is_baseline_not_an_answer(stack):
    run, _, inbox, data, *_ = stack
    held = json.dumps([{"number": 29, "title": "t", "url": "i29"}])
    (data / "comments-29.json").write_text(json.dumps([[_c(3, "OWNER", "old")]]))
    run([], issues_json=held)
    run([], issues_json=held)
    assert not [m for m in inbox() if "| ANSWERED |" in m]


def answer(i, body, at="2026-12-07T12:00:00Z", assoc="OWNER"):
    return {
        "id": i,
        "author_association": assoc,
        "body": body,
        "html_url": f"c{i}",
        "created_at": at,
    }


def labeled(data, n, at):
    event = {"event": "labeled", "label": {"name": "needs-human"}, "created_at": at}
    (data / f"events-{n}.json").write_text(json.dumps([[event]]))


def answered(inbox):
    return [m for m in inbox() if "| ANSWERED |" in m]


HELD = json.dumps([{"number": 29, "title": "Two disagreements", "url": "i29"}])


def test_agent_comment_from_owner_account_is_not_an_answer(stack):
    run, _, inbox, data, *_ = stack
    comments = data / "comments-29.json"
    comments.write_text("[[]]")
    run([], issues_json=HELD)
    comments.write_text(
        json.dumps([[answer(2, "[mlc:builder] I disagree"), answer(3, "\n [mlc:lead] noted")]])
    )
    run([])
    assert answered(inbox) == []


@pytest.mark.parametrize("zone", ["UTC", "Europe/Warsaw"])
def test_answer_before_first_good_poll_is_delivered(stack, zone):
    run, _, inbox, data, *_, env = stack
    env["TZ"] = zone
    run([], issues_json="[]")
    (data / "comments-29.json").write_text(
        json.dumps(
            [
                [
                    answer(1, "before the label", "2026-12-07T09:00:00Z"),
                    answer(2, "ok", "2026-12-07T11:00:00Z"),
                ]
            ]
        )
    )
    labeled(data, 29, "2026-12-07T10:00:00Z")
    (data / "comments-down").write_text("")
    run([], issues_json=HELD)
    assert answered(inbox) == []
    (data / "comments-down").unlink()
    run([])
    run([])
    assert answered(inbox) == ["owner | issue #29 | ANSWERED | ok | c2"]


def test_failed_comment_read_keeps_the_last_seen_id(stack):
    run, _, inbox, data, *_ = stack
    comments = data / "comments-29.json"
    comments.write_text(json.dumps([[answer(1, "old")]]))
    run([], issues_json=HELD)
    comments.write_text(json.dumps([[answer(1, "old"), answer(2, "go")]]))
    (data / "comments-down").write_text("")
    run([])
    (data / "comments-down").unlink()
    run([])
    assert answered(inbox) == ["owner | issue #29 | ANSWERED | go | c2"]


def test_owner_answer_on_needs_human_pr_tells_lead(stack):
    run, _, inbox, data, *_ = stack
    comments = data / "comments-31.json"
    comments.write_text("[[]]")
    held = pr(31, branch="claude/issue-30-x")
    held["labels"] = [{"name": "needs-human"}]
    held["isDraft"] = True
    run([held])
    comments.write_text(json.dumps([[answer(5, "merge it")]]))
    run([held])
    assert answered(inbox) == ["owner | PR #31 | ANSWERED | merge it | c5"]


def test_relabelled_item_only_reports_comments_after_the_new_label(stack):
    run, _, inbox, data, *_ = stack
    comments = data / "comments-29.json"
    comments.write_text("[[]]")
    run([], issues_json=HELD)
    run([], issues_json="[]")
    comments.write_text(
        json.dumps(
            [
                [
                    answer(1, "while unlabelled", "2026-12-07T09:00:00Z"),
                    answer(2, "new answer", "2026-12-07T11:00:00Z"),
                ]
            ]
        )
    )
    labeled(data, 29, "2026-12-07T10:00:00Z")
    run([], issues_json=HELD)
    assert answered(inbox) == ["owner | issue #29 | ANSWERED | new answer | c2"]
