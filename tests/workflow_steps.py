import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = {
    "review": ROOT / ".github" / "workflows" / "review.yml",
    "functional-test": ROOT / ".github" / "workflows" / "functional-test.yml",
}
KEYS = {"functional-test": "test_action", "review": "review_action"}
TEST_DECISIONS = ("agent", "carry", "skip", "fallback", "none")
REVIEW_DECISIONS = ("agent", "carry", "none")
_GATED = re.compile(
    r"(?:(?P<guard>always\(\)|!cancelled\(\)) && )?(?P<open>\()?"
    r"steps\.gate\.outputs\.(?P<key>\w+) == '[a-z]+'"
    r"(?: \|\| steps\.gate\.outputs\.(?P=key) == '[a-z]+')*(?(open)\))"
)


def workflow(name):
    return yaml.safe_load(WORKFLOWS[name].read_text())


def job(name):
    return next(iter(workflow(name)["jobs"].values()))


def steps(name):
    return job(name)["steps"]


def agent_step(name):
    return next(s for s in steps(name) if "claude-code-action" in s.get("uses", ""))


def step(name, key):
    return next(s for s in steps(name) if s.get("id") == key)


def gate_read(step):
    cond = step.get("if", "")
    if "steps.gate.outputs" not in cond:
        return None
    m = _GATED.fullmatch(cond)
    decisions = re.findall(r"== '([a-z]+)'", cond)
    assert m and (len(decisions) == 1 or m["open"]), f"step reads more than the decision: {cond!r}"
    return m["key"], frozenset(decisions), m["guard"]


def fires(step, key, decision):
    read = gate_read(step)
    return read is not None and read[0] == key and decision in read[1]
