import json
import os
import runpy
import subprocess
import sys
from pathlib import Path

GH_TIMEOUT_S = 30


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


def linked_issue(pr):
    link = runpy.run_path(str(Path(__file__).with_name("issue-link.py")))
    return link["issue_number"](read_api(f"pulls/{pr}"))


def issue_text(number):
    issue = read_api(f"issues/{number}")
    title, body = issue["title"], issue["body"] or ""
    if not isinstance(title, str) or not isinstance(body, str):
        raise TypeError("title or body is not text")
    return f"Issue #{number}: {title}\n\n{body}\n"


def collect(pr):
    what = f"PR #{pr}"
    try:
        number = linked_issue(pr)
        if number is None:
            return None, f"PR #{pr} has no linked issue"
        what = f"issue #{number}"
        return issue_text(number), f"read {what} for PR #{pr}"
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
    ) as error:
        return None, f"cannot read {what} ({type(error).__name__})"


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
