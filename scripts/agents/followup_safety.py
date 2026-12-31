import re

SAFETY_TERM = re.compile(
    r"firmware|input|auth|network|contract|ansible|estop|live[ _-]?mode|secret|socket"
    r"|0\.0\.0\.0|\bheld\b|\bstop(?:s|ped|ping)?\b|\bpaus(?:e|es|ed|ing)\b"
    r"|\breleas(?:e|es|ed|ing)\b|\bbind(?:s|ing)?\b|\btokens?\b",
    re.I,
)


def names_safety(text):
    return bool(SAFETY_TERM.search(text))
