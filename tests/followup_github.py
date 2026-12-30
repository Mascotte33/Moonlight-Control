import json
import subprocess

from followup_rest import REPO, body_of, kind, labels_of

HEAD = "a" * 40


class FakeGitHub:
    def __init__(self, items=(), pr=7, head=HEAD, branch="claude/issue-1", pr_labels=()):
        self.pull = {"body": "", "head": {"ref": branch}}
        self.pr_labels = [{"name": name} for name in pr_labels]
        self.rows = []
        self.refuse = set()
        self.before_read = None
        self.review(items, head)

    def review(self, items, head=HEAD):
        text = f"REVIEW: APPROVE\n<!-- reviewed-sha: {head} -->\nNON-BLOCKING\n"
        text += "".join(f"{n}. {item}\n" for n, item in enumerate(items, 1))
        user = {"login": "claude[bot]"}
        self.comments = [{"body": text, "user": user, "created_at": "2026-12-30T10:00:00Z"}]

    def add(self, body, *labels, state="open", **extra):
        number = 100 + len(self.rows)
        names = [{"name": name} for name in labels]
        row = {"number": number, "state": state, "body": body, "labels": names, **extra}
        self.rows.append(row)
        return row

    def __call__(self, *argv):
        path = argv[1]
        if kind(argv) == "comments":
            return json.dumps(self.comments)
        if kind(argv) == "list":
            return json.dumps(self.rows)
        if kind(argv) == "labels":
            return json.dumps(self.pr_labels)
        if kind(argv) == "create":
            self.check("create")
            self.add(body_of(argv), *labels_of(argv))
            return "{}"
        if path.startswith(f"{REPO}/pulls/"):
            return json.dumps(self.pull)
        row = next(r for r in self.rows if path == f"{REPO}/issues/{r['number']}")
        if "PATCH" in argv:
            self.check("patch")
            row["body"] = body_of(argv)
            return "{}"
        self.check("read")
        if self.before_read:
            self.before_read(row)
        return json.dumps(row)

    def check(self, call):
        if call in self.refuse:
            raise subprocess.CalledProcessError(1, "gh")
