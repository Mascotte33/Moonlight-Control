import json
import re
import sys

TRUSTED = ("claude[bot]", "github-actions[bot]")
KINDS = {
    "test": ("FUNCTIONAL-TEST", "tested-sha", ("PASS", "FAIL", "INFRA", "SKIPPED")),
    "review": ("REVIEW", "reviewed-sha", ("APPROVE", "CHANGES-REQUESTED")),
}


class VerdictError(ValueError):
    pass


def read_comments(text):
    decoder = json.JSONDecoder()
    comments = []
    pos = 0
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text):
            return comments
        value, pos = decoder.raw_decode(text, pos)
        comments.extend(value if isinstance(value, list) else [value])


def _author(comment):
    user = comment.get("user") or {}
    return user.get("login") if isinstance(user, dict) else None


def _kind(kind):
    if kind not in KINDS:
        raise VerdictError(f"unknown kind {kind!r}, expected one of {sorted(KINDS)}")
    return KINDS[kind]


def verdict_lines(kind, body):
    tag = _kind(kind)[0]
    line = re.compile(rf"^{re.escape(tag)}:[ \t]*([^\s(<]*)", re.MULTILINE)
    return [m.group(1).rstrip(".,;:*`") for m in line.finditer(body or "")]


def verdict(kind, comments, sha):
    tag, marker, allowed = _kind(kind)
    if not re.fullmatch(r"[0-9A-Za-z]+", sha or ""):
        raise VerdictError(f"head sha {sha!r} is not a commit sha")
    mark = re.compile(rf"{re.escape(marker)}: {re.escape(sha)}(?![0-9A-Za-z])")
    ordered = sorted(comments, key=lambda c: c.get("created_at") or "")
    found = None
    for comment in ordered:
        body = comment.get("body") or ""
        if _author(comment) not in TRUSTED or not mark.search(body):
            continue
        for value in verdict_lines(kind, body):
            if value not in allowed:
                raise VerdictError(f"{tag} value {value!r} is not one of {', '.join(allowed)}")
            found = value
    return found


def main(argv, stdin, stdout, stderr):
    if argv == ["trusted"]:
        stdout.write(json.dumps(list(TRUSTED)) + "\n")
        return 0
    if len(argv) != 2:
        stderr.write("usage: verdict.py test|review <head-sha> < comments.json\n")
        return 2
    try:
        value = verdict(argv[0], read_comments(stdin.read()), argv[1])
    except (VerdictError, json.JSONDecodeError, AttributeError) as err:
        stderr.write(f"verdict.py: {err}\n")
        return 2
    stdout.write(json.dumps({"value": value}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], sys.stdin, sys.stdout, sys.stderr))
