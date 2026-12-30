import re

SAFETY_PATH = re.compile(
    r"firmware|input|auth|network|contract|ansible|estop|live_mode|secret|socket"
    r"|\bstop(?:s|ped|ping)?\b|\bpaus(?:e|es|ed|ing)\b|\breleas(?:e|es|ed|ing)\b"
    r"|\bbind(?:s|ing)?\b|\btokens?\b",
    re.I,
)
