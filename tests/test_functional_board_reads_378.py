import json
import subprocess

import pytest
from postman_helpers import AGENTS, PWSH, READY_BODY, edits, issue

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


def node(n, status="Ready", labels=(), kind="Issue", repo="Mascotte33/Moonlight-Control"):
    return {
        "id": f"item-{n}",
        "status": {"name": status} if status else None,
        "content": {
            "type": kind,
            "number": n,
            "url": f"https://example.test/issues/{n}",
            "body": READY_BODY,
            "repository": {"nameWithOwner": repo},
            "labels": {"nodes": [{"name": name} for name in labels]},
        },
    }


def response(*nodes, more=False):
    page = {"hasNextPage": more, "endCursor": "c1" if more else None}
    return {"data": {"node": {"items": {"pageInfo": page, "nodes": list(nodes)}}}}


STRAYS = [
    {"id": "item-redacted", "status": None, "content": None},
    {"id": "item-draft", "status": {"name": "Ready"}, "content": {"type": "DraftIssue"}},
    {"id": "item-pull", "status": {"name": "Ready"}, "content": {"type": "PullRequest"}},
]


def raw_github(tmp_path, data, ready, pages, code=0):
    (data / "ready.raw").write_text(json.dumps(ready))
    (data / "pages.raw").write_text(json.dumps(pages))
    gh_api = tmp_path / "bin" / "gh-api"
    stub = gh_api.read_text().replace(
        "#!/bin/bash\n",
        "#!/bin/bash\n"
        'case "$*" in\n'
        f'  "api graphql"*) echo "$*" >> "{data}/graphql-calls.txt"\n'
        f'    f="{data}/ready.raw"; case "$*" in *--paginate*) f="{data}/pages.raw";; esac\n'
        '    cat "$f"\n'
        f"    exit {code};;\n"
        "esac\n",
        1,
    )
    gh_api.write_text(stub)


def test_dispatcher_reads_a_real_shaped_reply_and_skips_strays_and_held(stack, tmp_path):
    run, started, _, data, *_ = stack
    ready = response(
        *STRAYS,
        node(61),
        node(62),
        node(63, labels=("bug", "blocked")),
    )
    del ready["data"]["node"]["items"]["pageInfo"]
    raw_github(tmp_path, data, ready, [response()])
    run(running_txt="13\n")
    assert started() == ["61 0"]
    assert "item-63" not in (data / "edits.txt").read_text()
    calls = (data / "graphql-calls.txt").read_text()
    dispatch_calls = [c for c in calls.split("api graphql")[1:] if "--paginate" not in c]
    assert len(dispatch_calls) == 1
    assert "filter=status:Ready" in dispatch_calls[0]


@pytest.mark.parametrize("label", ["blocked", "needs-human"])
def test_dispatcher_reads_the_hold_label_on_the_last_item(stack, tmp_path, label):
    run, started, _, data, *_ = stack
    raw_github(tmp_path, data, response(node(61, labels=(label,))), [response()])
    run()
    assert started() == []
    assert not (data / "edits.txt").exists()


def test_dispatcher_keeps_board_order(stack, tmp_path):
    run, started, _, data, *_ = stack
    raw_github(tmp_path, data, response(node(72), node(71), node(73)), [response()])
    run()
    assert started() == ["72 0", "71 0"]


def test_dispatcher_starts_nothing_when_github_refuses_the_query(stack, tmp_path):
    run, started, inbox, data, *_ = stack
    refused = {**response(node(61)), "errors": [{"type": "RATE_LIMITED"}]}
    raw_github(tmp_path, data, refused, [refused], code=1)
    run()
    assert started() == []
    assert not (data / "edits.txt").exists()
    assert not any("dispatcher" in m for m in inbox())


def test_board_sync_reads_status_from_the_last_page_and_ignores_strays(stack, tmp_path):
    run, _, _, data, *_ = stack
    pages = [
        response(*STRAYS, node(31, "Done", repo="Mascotte33/Moonlight"), more=True),
        response(node(31, "In progress")),
    ]
    raw_github(tmp_path, data, response(), pages)
    run([], issues_all_json=json.dumps([issue(31, "CLOSED")]))
    assert edits(data) == [("item-31", "o-Done")]
    assert not (data / "adds.txt").exists()


def test_board_sync_reports_a_refused_read_and_retries(stack, tmp_path):
    run, _, inbox, data, *_ = stack
    gh_api = tmp_path / "bin" / "gh-api"
    original = gh_api.read_text()
    refused = {**response(), "errors": [{"type": "RATE_LIMITED"}]}
    raw_github(tmp_path, data, response(), [refused], code=1)
    files = {"issues_all_json": json.dumps([issue(31, "CLOSED")])}
    run([], **files)
    run([], **files)
    assert not (data / "edits.txt").exists()
    assert not (data / "adds.txt").exists()
    assert sum("reading the board failed" in m for m in inbox()) == 1
    gh_api.write_text(original)
    raw_github(tmp_path, data, response(), [response(node(31, "In progress"))])
    run([], **files)
    assert edits(data) == [("item-31", "o-Done")]


@pytest.mark.parametrize("script", ["dispatch.ps1", "board-sync.ps1"])
def test_no_board_script_uses_item_list(script):
    text = (AGENTS / script).read_text()
    assert "item-list" not in text
    assert "api graphql" in text


def test_fake_gh_rejects_item_list(stack, tmp_path):
    *_, data, _, _, env = stack
    result = subprocess.run(  # noqa: S603 - fixed argv against the fake gh
        [str(tmp_path / "bin" / "gh"), "project", "item-list", "1"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1
    assert "item-list" in (data / "graphql.txt").read_text()
