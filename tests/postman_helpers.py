import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


AGENTS = ROOT / "scripts" / "agents"


PWSH = shutil.which("pwsh")


GIT = shutil.which("git")


HEAD_TIME = "2026-11-24T10:00:00Z"


LATER = "2026-11-24T11:00:00Z"


def pr(number=15, head="aaa", checks="SUCCESS", review=None, test=None, branch="claude/issue-13"):
    comments = [
        {"createdAt": LATER, "body": f"{k}: {v}\n<!-- {m}-sha: {head} -->"}
        for k, m, v in (("REVIEW", "reviewed", review), ("FUNCTIONAL-TEST", "tested", test))
        if v
    ]
    return {
        "number": number,
        "headRefName": branch,
        "headRefOid": head,
        "isDraft": False,
        "labels": [],
        "mergeable": "MERGEABLE",
        "statusCheckRollup": [{"name": "python", "workflowName": "CI", "conclusion": checks}],
        "comments": comments,
        "commits": [{"oid": head, "committedDate": HEAD_TIME}],
        "url": f"https://example.test/pull/{number}",
    }


COMMENTS_JQ = (
    "[[.[] | select(.number == $n) | .comments[]? | {body, created_at: .createdAt, "
    'user: (.user // {login: "github-actions[bot]"})}]]'
)


PULLS_JQ = (
    "map({number, title, draft: .isDraft, html_url: .url, "
    "head: {ref: .headRefName, sha: .headRefOid},"
    " labels: [.labels[]? | {name}]})"
)


PULL_JQ = (
    '.[] | select(.number == $n) | {mergeable: (if .mergeable == "MERGEABLE" then true '
    'elif .mergeable == "CONFLICTING" then false else null end), '
    'state: (.state // "open"), draft: .isDraft, labels: [.labels[]? | {name}], '
    "head: {ref: .headRefName, sha: .headRefOid}}"
)


COMMITS_JQ = (
    "[[.[] | select(.number == $n) | .commits[] | "
    "{sha: .oid, commit: {committer: {date: .committedDate}}, "
    'author: {login: (.authors[0].login // "")}}]]'
)


RUNS_JQ = (
    "first(.[] | select(.headRefOid == $h)) | {check_runs: [.statusCheckRollup[] | "
    "select(.context | not) | {name, started_at: .startedAt, completed_at: .completedAt, "
    'check_suite: {id: (.workflowName // "none")}, '
    'conclusion: (if (.conclusion // "") == "" then null '
    "else (.conclusion | ascii_downcase) end)}]}"
)


WORKFLOW_RUNS_JQ = (
    "first(.[] | select(.headRefOid == $h)) | {workflow_runs: [.statusCheckRollup[] "
    "| select(.workflowName) | {name: .workflowName, check_suite_id: .workflowName}] | unique}"
)


VIEW_JQ = (
    '{state: (.state | ascii_downcase), merged: (.state == "MERGED"), title, html_url: .url, '
    "head: {ref: .headRefName}}"
)


ISSUES_JQ = (
    "[[.[] | {number, state: (.state | ascii_downcase), created_at: .createdAt, labels, body, "
    "html_url: .url}]]"
)


PAGE_JQ = (
    "def page(xs): {data: {node: {items: {nodes: [xs[] | {id, status: {name: .status}, content: ("
    "(.content | {type, number, url, body, repository: {nameWithOwner: .repository}}) "
    "+ {labels: {nodes: [.labels[]? | {name: .}]}})}]}}}}; "
)
READY_JQ = PAGE_JQ + "page(.items)"
BOARD_JQ = PAGE_JQ + "[page(.items[:1]), page(.items[1:])]"


HELD_JQ = "[[.[] | {number, title, html_url: .url}]]"


def tokens_commits(age_hours):
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - age_hours * 3600))
    return json.dumps([{"commit": {"committer": {"date": at}}}])


def build_stack(tmp_path):
    bin_dir = tmp_path / "bin"
    scripts = tmp_path / "agents"
    data = tmp_path / "data"
    state = tmp_path / "state"
    for d in (bin_dir, scripts, data, state):
        d.mkdir()
    agents = (
        "postman",
        "usage",
        "invoke-wsl",
        "wait-inbox",
        "ci-runner-switch",
        "dispatch",
        "claude-scope",
        "oversize-scope",
        "update-checkout",
        "verdict",
        "flatten-pages",
        "get-open-prs",
        "get-ai-runs",
        "board-sync",
        "done-issues",
        "other-repo-exits",
        "escalation",
        "ci-colour",
        "lead-rotate",
        "tokens-stale",
        "deadline",
        "launch-login",
        "fallback-token",
        "fallback-limit",
        "refuse-token",
    )
    for name in (f"{a}.ps1" for a in agents):
        shutil.copy(AGENTS / name, scripts / name)
    for name in ("read-exits.sh", "read-usage.sh", "fallback-token.sh", "probe-fallback.sh"):
        shutil.copy(AGENTS / name, scripts / name)
    (scripts / "followup-issue.py").write_text(
        f'open("{data}/followup.txt", "a").write("run\\n")\n'
    )
    (tmp_path / "ci").mkdir()
    for name in ("verdict.py", "merge-pr.ps1"):
        shutil.copy(ROOT / "scripts" / "ci" / name, tmp_path / "ci" / name)
    (scripts / "start-builder.ps1").write_text(
        "param($Issue, $Round = 0, $Repo, $Login)\n"
        f'Add-Content "{data}/logins.txt" "$Issue $Login"\n'
        f'Add-Content "{data}/started.txt" ("$Issue $Round $Repo".TrimEnd())\n'
        f'if (Test-Path "{data}/restart-crashes") {{ Add-Content "{data}/exits.txt" "$Issue 1" }}\n'
    )
    (scripts / "ensure-agent-tasks.ps1").write_text(
        f'Add-Content "{data}/ensured.txt" "run"\n'
        f'if (Test-Path "{data}/ensure-fails") {{ throw "register refused" }}\n'
    )
    (scripts / "start-auditor.ps1").write_text(f'Add-Content "{data}/started.txt" "auditor"\n')
    (scripts / "notify-user.ps1").write_text(
        f'param($Title, $Text, $Url)\nAdd-Content "{data}/toasts.txt" "$Title | $Text | $Url"\n'
    )
    (bin_dir / "gh-api").write_text(
        "#!/bin/bash\n"
        'a="$*"\n'
        'n="${a#*/pulls/}"; n="${n%%/*}"; n="${n%%\\?*}"\n'
        'case "$a" in\n'
        f'  *"filter=status:Ready"*) jq -c \'{READY_JQ}\' "{data}/board.json";;\n'
        f'  "api graphql --paginate --slurp"*"ProjectV2"*) echo x >> "{data}/board-polls.txt"; '
        f"jq -c '{BOARD_JQ}' \"{data}/board.json\";;\n"
        f'  *"repos/Mascotte33/Moonlight/labels"*) [ -e "{data}/labels-down" ] && exit 1; '
        f'cat "{data}/other-labels.txt";;\n'
        f'  *"-X PUT"*"/merge"*) [ -e "{data}/merge-fails" ] && exit 1; '
        f'echo "$n" >> "{data}/merged.txt"; echo "$a" >> "{data}/merge-args.txt";;\n'
        f'  *"-X DELETE"*"/labels/in-progress"*) n="${{a#*/issues/}}"; '
        f'echo "${{n%%/*}}" >> "{data}/released.txt";;\n'
        f'  *"-X DELETE"*) echo "${{a##*/heads/}}" >> "{data}/deleted.txt";;\n'
        f'  *"/pulls?state=closed"*) cat "{data}/closed-prs.json";;\n'
        f'  *"/issues?labels=agent-ready&state=open"*) echo x >> "{data}/queue-polls.txt"; '
        f'[ -e "{data}/queue-hang" ] && exec sleep 90; '
        f'cat "{data}/agent-ready.json";;\n'
        f'  *"/issues?labels=in-progress"*) cat "{data}/in-progress.json";;\n'
        f'  *"-X PUT"*"/update-branch"*) [ -e "{data}/update-fails" ] && exit 1; '
        f'echo "$n" >> "{data}/updated.txt";;\n'
        f'  *"/pulls?state=open"*) [ -e "{data}/gh-down" ] && exit 1; '
        f'jq "$PULLS_JQ" "{data}/prs.json";;\n'
        f'  *"/pulls/"*"/commits"*) jq --argjson n "$n" "$COMMITS_JQ" "{data}/prs.json";;\n'
        f'  *"/pulls/"*) [ -e "{data}/gh-down" ] && exit 1; '
        f'if [ -s "{data}/view.json" ]; then jq "$VIEW_JQ" "{data}/view.json"; '
        f'else jq --argjson n "$n" "$PULL_JQ" "{data}/prs.json"; fi;;\n'
        f'  *"/commits?sha=agent-data&path=tokens.jsonl"*) '
        f'[ -e "{data}/tokens-down" ] && exit 1; cat "{data}/tokens-commits.json";;\n'
        f'  *"/commits/"*"/check-runs"*) [ -e "{data}/checks-down" ] && exit 1; '
        f'h="${{a#*/commits/}}"; '
        f'jq --arg h "${{h%%/*}}" "$RUNS_JQ" "{data}/prs.json";;\n'
        f'  *"/actions/runs?head_sha="*) h="${{a#*head_sha=}}"; '
        f'jq --arg h "${{h%%&*}}" "$WORKFLOW_RUNS_JQ" "{data}/prs.json";;\n'
        f'  *"/issues/"*"/events"*) a="$*"; n="${{a#*/issues/}}"; n="${{n%%/*}}"; '
        f'if [ -e "{data}/events-$n.json" ]; then cat "{data}/events-$n.json"; '
        f"else echo '[[]]'; fi;;\n"
        f'  *"/issues/"*"/comments"*) [ -e "{data}/comments-down" ] && exit 1; '
        f'a="$*"; n="${{a#*/issues/}}"; n="${{n%%/*}}"; '
        f'if [ -e "{data}/comments-$n.json" ]; then cat "{data}/comments-$n.json"; '
        f'else jq --argjson n "$n" "$COMMENTS_JQ" "{data}/prs.json"; fi;;\n'
        f'  *"/issues/"[0-9]*) cat "{data}/issue.json";;\n'
        f'  *"/issues?"*"state=all"*) [ -e "{data}/gh-down" ] && exit 1; '
        f'[ -e "{data}/sync-down" ] && exit 1; echo x >> "{data}/issues-polls.txt"; '
        f'jq "$ISSUES_JQ" "{data}/issues-all.json";;\n'
        f'  *"/issues?"*"needs-human"*) [ -e "{data}/gh-down" ] && exit 1; '
        f'jq "$HELD_JQ" "{data}/issues.json";;\n'
        f'  *) cat "{data}/annotations.txt";;\n'
        "esac\n"
    )
    (bin_dir / "gh").write_text(
        "#!/bin/bash\n"
        f'case "$1 $2" in\n'
        f'  "api "*) exec "{bin_dir}/gh-api" "$@";;\n'
        f'  "run list") case "$*" in *--status*) cat "{data}/failed-runs.json";; '
        f'*"--json status"*) cat "{data}/ai-runs.json";; '
        "*functional-test.yml*) echo '[]';; "
        "*) echo '[{\"databaseId\": 7}]';; esac;;\n"
        f'  "run rerun") echo "$3" >> "{data}/rerun.txt";;\n'
        f'  "run view") cat "{data}/run-view.json";;\n'
        f'  "variable get") [ -e "{data}/var.txt" ] && cat "{data}/var.txt" || exit 1;;\n'
        f'  "variable set") [ -e "{data}/var-locked" ] && exit 1; echo "$5" > "{data}/var.txt";;\n'
        f'  "variable delete") rm -f "{data}/var.txt";;\n'
        f'  "project field-list") cat "{data}/fields.json";;\n'
        f'  "project item-add") [ -e "{data}/add-down" ] && exit 1; '
        f'echo "$*" >> "{data}/adds.txt"; echo \'{{"id": "new-item"}}\';;\n'
        f'  "project item-edit") [ -e "{data}/edit-down" ] && exit 1; '
        f'echo "$*" >> "{data}/edits.txt";;\n'
        f'  "issue edit") ;;\n'
        f'  *) echo "GraphQL-backed gh call: $*" >> "{data}/graphql.txt"; exit 1;;\n'
        "esac\n"
    )
    (bin_dir / "wsl.exe").write_text(
        "#!/bin/bash\n"
        f'echo "$*" >> "{data}/wsl-args.txt"\n'
        f'[ -e "{data}/wsl-hang" ] && exec sleep 60\n'
        f'[ -e "{data}/wsl-fail" ] && '
        "{ printf 'T\\0h\\0e\\0\\nError\\n'; exit 1; }\n"
        'case "$*" in\n'
        f'  *lead-session-tokens*) [ -e "{data}/lead-down" ] && exit 1; '
        f'[ -e "{data}/lead-glob.txt" ] && exec "{sys.executable}" '
        f'"{AGENTS}/lead-session-tokens.py" --glob "$(cat "{data}/lead-glob.txt")";;\n'
        f'  *"echo token"*) cat "{data}/token.txt";;\n'
        f'  *"claude -p ok"*) echo x >> "{data}/probes.txt"; cat "{data}/probe.txt";;\n'
        f'  *rate_limit_event*) cat "{data}/usage.txt";;\n'
        f'  *pgrep*) cat "{data}/running.txt";;\n'
        f'  *"rm -f"*) [ -e "{data}/rm-fail" ] && exit 1; '
        f'echo "$*" >> "{data}/removed.txt"; : > "{data}/exits.txt";;\n'
        f'  *.exit*) cat "{data}/exits.txt";;\n'
        "esac\n"
    )
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    for name in (
        "usage.txt",
        "running.txt",
        "exits.txt",
        "annotations.txt",
        "token.txt",
        "probe.txt",
    ):
        (data / name).write_text("")
    (data / "prs.json").write_text("[]")
    (data / "other-labels.txt").write_text("bug\nsafety-critical\n")
    (data / "issue.json").write_text('{"state": "open"}')
    (data / "closed-prs.json").write_text("[]")
    (data / "in-progress.json").write_text("[]")
    (data / "issues.json").write_text("[]")
    (data / "ai-runs.json").write_text("[]")
    (data / "failed-runs.json").write_text("[]")
    (data / "board.json").write_text('{"items": []}')
    (data / "tokens-commits.json").write_text(tokens_commits(0))
    (data / "issues-all.json").write_text("[]")
    names = ("Backlog", "Ready", "In progress", "Review", "Done")
    (data / "fields.json").write_text(
        json.dumps(
            {
                "fields": [
                    {
                        "name": "Status",
                        "id": "FIELD",
                        "options": [{"name": n, "id": "o-" + n.replace(" ", "")} for n in names],
                    }
                ]
            }
        )
    )
    env = dict(
        os.environ,
        PATH=f"{bin_dir}:{os.environ['PATH']}",
        COMMENTS_JQ=COMMENTS_JQ,
        PULLS_JQ=PULLS_JQ,
        PULL_JQ=PULL_JQ,
        COMMITS_JQ=COMMITS_JQ,
        RUNS_JQ=RUNS_JQ,
        WORKFLOW_RUNS_JQ=WORKFLOW_RUNS_JQ,
        VIEW_JQ=VIEW_JQ,
        ISSUES_JQ=ISSUES_JQ,
        HELD_JQ=HELD_JQ,
    )

    def run(prs=None, code=0, extra=(), stdin=None, timeout=120, **files):
        if prs is not None:
            (data / "prs.json").write_text(json.dumps(prs))
        for name, text in files.items():
            (data / name.replace("_", ".").replace("issues.all", "issues-all")).write_text(text)
        result = subprocess.run(  # noqa: S603 - fixed argv, stubbed tools
            [
                PWSH,
                "-NoProfile",
                "-File",
                str(scripts / "postman.ps1"),
                "-StateDir",
                str(state),
                *extra,
            ],
            env=env,
            stdin=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        assert result.returncode == code, result.stdout + result.stderr
        return result

    def started():
        f = data / "started.txt"
        return f.read_text().split("\n")[:-1] if f.exists() else []

    def inbox():
        return [p.read_text().strip() for p in sorted((state / "inbox").glob("*.msg"))]

    return run, started, inbox, data, scripts, state, env


def not_stalled(msgs):
    return [m for m in msgs if "| STALLED |" not in m]


def usage(status="allowed", resets_in=3600, week_util=0.4, week_resets_in=5 * 86400):
    now = int(time.time())
    return json.dumps(
        {
            "type": "rate_limit_event",
            "rate_limit_info": {
                "status": status,
                "resetsAt": now + resets_in,
                "rateLimitType": "five_hour",
                "unifiedWindows": {
                    "seven_day": {"utilization": week_util, "resetsAt": now + week_resets_in}
                },
            },
        }
    )


READY_BODY = "## Acceptance criteria\n- x works, a test covers it\n\n## Files\n- a.py\n"


def board(*items):
    return json.dumps(
        {
            "items": [
                {
                    "id": f"item-{n}",
                    "status": status,
                    "content": {
                        "type": "Issue",
                        "number": n,
                        "body": body,
                        "url": f"https://example.test/issues/{n}",
                        "repository": "Mascotte33/Moonlight-Control",
                    },
                }
                for n, status, body in items
            ]
        }
    )


def human(oid, at=HEAD_TIME):
    return {
        "oid": oid,
        "committedDate": at,
        "authors": [{"login": "Mascotte33"}, {"login": "claude"}],
    }


def verdicts(review_sha, test_sha, at="2026-11-24T12:00:00Z"):
    return [
        {"createdAt": at, "body": f"REVIEW: APPROVE\n<!-- reviewed-sha: {review_sha} -->"},
        {"createdAt": at, "body": f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {test_sha} -->"},
    ]


def wsl_messages(inbox):
    return [m for m in inbox() if m.startswith("postman | wsl | FAILED |")]


SYNC_BODY = READY_BODY


def issue(n, state="OPEN", labels=(), body=SYNC_BODY, created="2026-11-01T00:00:00Z"):
    return {
        "number": n,
        "state": state,
        "createdAt": created,
        "body": body,
        "url": f"https://example.test/issues/{n}",
        "labels": [{"name": label} for label in labels],
    }


def edits(data):
    f = data / "edits.txt"
    lines = f.read_text().split("\n")[:-1] if f.exists() else []
    return [
        (ln.split("--id ")[1].split()[0], ln.split("--single-select-option-id ")[1]) for ln in lines
    ]


def board_with_labels(rows, issues):
    data = json.loads(board(*rows))
    by_number = {i["number"]: [lb["name"] for lb in i["labels"]] for i in issues}
    for it in data["items"]:
        it["labels"] = by_number.get(it["content"]["number"], [])
    return json.dumps(data)


def sync(stack, status, issues, prs=None, running=""):
    run, _, _, data, *_ = stack
    run(
        prs,
        board_json=board_with_labels([(issues[0]["number"], status, SYNC_BODY)], issues),
        issues_all_json=json.dumps(issues),
        running_txt=running,
    )
    return edits(data)


def _git(cwd, *args):
    return subprocess.run(  # noqa: S603 - fixed git argv in a temp repo
        [GIT, "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _postman_checkout(tmp_path, scripts):
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "repo"
    agents = repo / "scripts" / "agents"
    agents.mkdir(parents=True)
    for f in scripts.iterdir():
        shutil.copy(f, agents / f.name)
    (repo / "scripts" / "ci").mkdir()
    for name in ("verdict.py", "merge-pr.ps1"):
        shutil.copy(ROOT / "scripts" / "ci" / name, repo / "scripts" / "ci" / name)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one")
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "main")
    _git(repo, "switch", "-q", "--detach")
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", str(origin), str(other))
    (other / "new.txt").write_text("x")
    _git(other, "add", ".")
    _git(other, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "two")
    _git(other, "push", "-q", "origin", "main")
    return repo, _git(other, "rev-parse", "HEAD")


def _checkout_msgs(state):
    return [
        p.read_text().strip()
        for p in sorted((state / "inbox").glob("*.msg"))
        if "| checkout |" in p.read_text()
    ]
