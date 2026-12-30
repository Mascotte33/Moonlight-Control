import re

STRONG = (
    r"firmware|input|auth|network|contract|ansible|estop|live_mode|secret"
    r"|\bstop(?:s|ped|ping)?\b|\bpaus(?:e|es|ed|ing)\b|\breleas(?:e|es|ed|ing)\b"
)
STRONG_SAFETY = re.compile(STRONG, re.I)
SAFETY_PATH = re.compile(rf"{STRONG}|socket|\bbind(?:s|ing)?\b|\btokens?\b", re.I)
