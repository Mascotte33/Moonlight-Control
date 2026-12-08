import importlib.util
import json
import subprocess
from pathlib import Path

ISSUE_LINK = Path(__file__).resolve().parents[1] / "ci" / "issue-link.py"


def issue_number(info):
    spec = importlib.util.spec_from_file_location("issue_link", ISSUE_LINK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.issue_number(info)


def fetch_prs(repo):
    try:
        done = subprocess.run(  # noqa: S603 fixed gh argv, no shell
            [  # noqa: S607 gh resolved from PATH by design
                "gh",
                "pr",
                "list",
                "-R",
                repo,
                "--state",
                "all",
                "--limit",
                "1000",
                "--json",
                "number,headRefName,body,state",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        prs = json.loads(done.stdout)
    except (OSError, ValueError, subprocess.CalledProcessError):
        return []
    return prs if isinstance(prs, list) else []


def link(rows, prs):
    issue_of, prs_of = {}, {}
    for pr in prs:
        try:
            number = pr["number"]
            info = {"head": {"ref": pr.get("headRefName")}, "body": pr.get("body")}
            issue = issue_number(info)
        except (KeyError, TypeError, AttributeError):
            continue
        if issue is None:
            continue
        issue_of[number] = issue
        if pr.get("state") != "CLOSED":
            prs_of.setdefault(issue, []).append(number)
    for row in rows:
        if row["issue"] is None:
            row["issue"] = issue_of.get(row["pr"])
        found = prs_of.get(row["issue"], [])
        if row["pr"] is None and len(found) == 1:
            row["pr"] = found[0]
    return rows
