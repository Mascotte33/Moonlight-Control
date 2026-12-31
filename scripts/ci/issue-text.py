import json
import os
import re
import runpy
import subprocess
import sys
from pathlib import Path

GH_TIMEOUT_S = 30
HTTP_CODE = re.compile(rb"\bHTTP (\d{3})\b")


class RefusedIssueError(Exception):
    pass


def read_api(path):
    done = subprocess.run(  # noqa: S603 - fixed gh argv, no shell
        ["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}"],  # noqa: S607 - gh from PATH
        capture_output=True,
        timeout=GH_TIMEOUT_S,
        check=True,
    )
    found = json.loads(done.stdout)
    if not isinstance(found, dict):
        raise TypeError("not an object")
    return found


def sibling(name):
    return runpy.run_path(str(Path(__file__).with_name(name)))


def linked_issue(pr):
    return sibling("issue-link.py")["issue_number"](read_api(f"pulls/{pr}"))


def trusted_author(issue):
    if issue["author_association"] == "OWNER":
        return True
    return (issue["user"] or {}).get("login") in sibling("verdict.py")["TRUSTED"]


def issue_text(number):
    issue = read_api(f"issues/{number}")
    if "pull_request" in issue:
        raise RefusedIssueError(f"#{number} is a pull request, not an issue")
    if not trusted_author(issue):
        raise RefusedIssueError(f"issue #{number} was not written by the owner or a trusted bot")
    title, body = issue["title"], issue["body"] or ""
    if not isinstance(title, str) or not isinstance(body, str):
        raise TypeError("title or body is not text")
    return f"Issue #{number}: {title}\n\n{body}\n"


def reason(error):
    code = HTTP_CODE.search(getattr(error, "stderr", None) or b"")
    return type(error).__name__ + (f", HTTP {code.group(1).decode()}" if code else "")


def collect(pr):
    what = f"PR #{pr}"
    try:
        number = linked_issue(pr)
        if number is None:
            return None, f"PR #{pr} has no linked issue"
        what = f"issue #{number}"
        return issue_text(number), f"read {what} for PR #{pr}"
    except RefusedIssueError as refused:
        return None, str(refused)
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
    ) as error:
        return None, f"cannot read {what} ({reason(error)})"


def main():
    pr, out = int(sys.argv[1]), Path(sys.argv[2])
    text, log = collect(pr)
    if text is None:
        text = f"Issue text not available: {log}\n"
        log = f"::warning::{log}, the agent runs without the issue text"
    out.write_text(text, encoding="utf-8", errors="replace")
    print(log)


if __name__ == "__main__":
    main()
