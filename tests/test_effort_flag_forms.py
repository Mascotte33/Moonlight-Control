import re

import pytest

FLAG = r"--effort[=\s]+(\S+)"
HIGH = r"\b(high|xhigh|max)\b"


@pytest.mark.parametrize(
    "text", ["--effort=high", "--effort high", "--effort=max", '--effort="xhigh"']
)
def test_capped_effort_forms_are_detected(text):
    flags = re.findall(FLAG, text)
    assert flags and re.search(HIGH, flags[0])


@pytest.mark.parametrize("text", ["--effort=medium", "--effort low"])
def test_allowed_effort_forms_pass(text):
    assert not re.search(HIGH, re.findall(FLAG, text)[0])
