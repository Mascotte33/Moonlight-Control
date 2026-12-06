import re

CLASSES = (
    (
        "safety",
        r"safety|estop|e-stop|stop path|releas|firmware|live_mode|secret|0\.0\.0\.0"
        r"|\bbind|auth|injection|input path",
    ),
    ("docs/feature map", r"feature map|verify/features|docs?\b|readme|documentation|lessons\.md"),
    ("tests", r"\btests?\b|regression|coverage|assert|flaky|untested|pytest|skipped"),
    (
        "style",
        r"ruff|lint|format|comment|naming|style|typo|unused|dead code|import|one functionality",
    ),
)
OTHER = "other"
ALL = tuple(name for name, _ in CLASSES) + (OTHER,)


def classify(text):
    for name, pattern in CLASSES:
        if re.search(pattern, text or "", re.IGNORECASE):
            return name
    return OTHER
