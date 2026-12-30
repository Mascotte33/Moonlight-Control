import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts" / "ci"), str(ROOT / "scripts" / "agents")]

from followup_safety import SAFETY_PATH, STRONG_SAFETY  # noqa: E402
from followup_scope import NAMED  # noqa: E402
from verdict import TRUSTED, verdict_lines  # noqa: E402

REMARK = r"(?:(\([^()]*\))[*:.,;!\s]*)?"
HEADER = re.compile(rf"^\s*(?:#+\s*)?\**NON-BLOCKING\b\**:?\**\s*{REMARK}$", re.I)
INLINE = re.compile(
    r"^\s*(?:(?:\d+\.|[-*])\s+)?\**NON-BLOCKING\b\**\s*(?:[:\u2014\u2013-]\s*)?\**\s*(\S.*)$",
    re.I,
)
NONE_ONLY = re.compile(r"\W*none\W*", re.I)
NO_FINDINGS = re.compile(r"\W*no (?:(?:new|open|other|non-blocking) )?findings?\W*", re.I)
NONE = re.compile(
    r"\W*none\b(?:\W*(?:(?:(?:in|at) )?this (?:round|time|review)|new|found|left|remaining|open"
    r"|worth a fix))?(?:\W*$|\s*[.;,:]\W*(?P<rest>\w.*)$)",
    re.I,
)
FIXED = re.compile(r":\s*\**(?:fixed|resolved)\**\s*(?:[.,;]|$)", re.I)
ALL_FIXED = re.compile(
    r"(?:both|all|the)\b[^.:]*\bfindings?\b[^.:]*\b(?:is|are|were) (?:now )?(?:fixed|resolved)\W*",
    re.I,
)
DOUBT = re.compile(
    r"\b(?:but|however|still|except|although|though|yet|only|unless|not|new|remain\w*|part(?:ly|ially)"
    r"|mostly|missing|should|could|needs?|consider|instead|regression|problem|leaks?|wrong|broken"
    r"|never|nothing|cannot|\w+n['\u2019]t|without|no(?! longer)|skips?|lacks?|untested|fails"
    r"|breaks?|hangs?|slow\w*|crash\w*|los(?:t|es?)|rac(?:e|es|y)|fix(?:es)?:)(?!\w)",
    re.I,
)
EARLIER = re.compile(r"\s*(?:,|(?:\d+\s*)?\()")
HARMLESS = re.compile(
    r"\bnow (?:says|requires|covers|includes|carries)\b|\btest covers\b|\bdo keep\b|\bsays so\b"
    r"|^see `|^with a test\b",
    re.I,
)
CARRIED = re.compile(r"^REVIEW:.*\(carried over from ([0-9a-f]{40})\b", re.M)
ITEM = re.compile(r"^\s*(?:\d+\.|[-*])\s+(\S.*)$")
OTHER_SECTION = re.compile(r"^\s*(?:#+\s|\**BLOCKING\b)", re.I)


def is_none(text):
    if NO_FINDINGS.fullmatch(text):
        return True
    found = NONE.match(text)
    if not found:
        return False
    rest = found["rest"]
    return not rest or bool(ALL_FIXED.fullmatch(rest) and not DOUBT.search(rest))


def only_reports_a_fix(text):
    found = FIXED.search(text)
    if not found or not EARLIER.match(text) or re.search(r"[.!?]\s", text[: found.start()]):
        return False
    if STRONG_SAFETY.search(text) or SAFETY_PATH.search(text[: found.start()]):
        return False
    rest = text[found.end() :].strip("* ")
    sentences = [s for s in re.split(r"[.;!?]\s+", rest) if s]
    return not DOUBT.search(rest) and all(HARMLESS.search(s) for s in sentences)


def section_header(line):
    header = HEADER.match(line)
    remark = header and header[1]
    if remark and (NONE_ONLY.fullmatch(remark) or "`" in remark or NAMED.search(remark)):
        return None
    return header


def non_blocking_items(body):
    items = []
    inside = False
    remark_only = False
    blank = False
    for line in body.splitlines():
        if not line.strip():
            blank = True
            continue
        if inside and line[:2].isspace():
            blank = False
            continue
        if inside and blank and not ITEM.match(line):
            inside = False
        blank = False
        if remark_only and (is_none(line) or (inside and ITEM.match(line))):
            items.pop()
            remark_only = False
        header = section_header(line)
        inline = None if header else INLINE.match(line)
        if inline:
            items.append(inline.group(1).strip())
            remark_only = False
        elif header:
            inside = True
            remark_only = bool(header[1])
            if remark_only:
                items.append(header[1])
        elif OTHER_SECTION.match(line) or verdict_lines("review", line.lstrip()):
            inside = False
        elif inside and ITEM.match(line):
            items.append(ITEM.match(line).group(1).strip())
        remark_only = remark_only and inside
    return [i for i in items if not is_none(i) and not only_reports_a_fix(i)]


def review_body(comments, head):
    mark = f"reviewed-sha: {head}"
    found = None
    rows = [c for c in comments if isinstance(c, dict)]
    for c in sorted(rows, key=lambda c: c.get("created_at") or ""):
        user = c.get("user") or {}
        user = user if isinstance(user, dict) else {}
        body = c.get("body") or ""
        if user.get("login") in TRUSTED and mark in body and verdict_lines("review", body):
            found = body
    return found


def original_review(comments, head):
    seen = set()
    body = review_body(comments, head)
    while body and (carried := CARRIED.search(body)) and carried[1] not in seen:
        seen.add(carried[1])
        body = review_body(comments, carried[1])
    return body
