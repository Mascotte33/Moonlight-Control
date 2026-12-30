import re

from followup_safety import SAFETY_PATH

NAMED_EARLIER = r"(?:\d+ )?\((?P<bracket>[^()]+)\)"
TITLED_EARLIER = r", (?P<title>[a-z]+(?: [a-z]+){0,6})"
PLACE = r"`[\w./-]*(?::\d+(?:-\d+)?)?`"
POINTER = rf"(?P<pointer>See {PLACE}(?: and {PLACE})?\.|{PLACE} says so\.)"
REPORT = re.compile(
    rf"(?:{NAMED_EARLIER}|{TITLED_EARLIER}): ?(?:\*\*)?(?:fixed|resolved)(?:\*\*)?"
    rf"(?:, with a test)?\.?(?:\*\*)?(?: (?:{POINTER}|(?P<known>\S.*)))?",
    re.I,
)
JOINED = re.compile(r"\b(?:and|or|but|while|not|so|yet|though|although|because)\b", re.I)
KNOWN_FROM_470 = {
    "`dead_url` and `run_wake` hold the port through `closed_port()` for as long as it is used,"
    " and a second guard test covers `bind((..., 0))`. The allowed files other than `own_port.py`"
    " do keep their sockets open.",
    "It now requires `RefreshLimitSeconds` in the output, so a failed bind on the held port no"
    " longer satisfies it.",
}


def only_reports_a_fix(text):
    report = REPORT.fullmatch(text)
    if not report or (report["known"] and report["known"] not in KNOWN_FROM_470):
        return False
    if report["title"] and JOINED.search(report["title"]):
        return False
    named = " ".join(filter(None, (report["bracket"], report["title"], report["pointer"])))
    return not SAFETY_PATH.search(named)
