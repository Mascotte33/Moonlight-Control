import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "model_price", ROOT / "scripts" / "agents" / "model_price.py"
)
model_price = importlib.util.module_from_spec(spec)
spec.loader.exec_module(model_price)
MODEL = re.compile(
    r"--model \$\{\{ steps\.gate\.outputs\.risk == 'high' && '([^']+)' \|\| '([^']+)' \}\}"
)


def choices(name):
    return MODEL.findall((ROOT / ".github" / "workflows" / name).read_text())


def test_functional_tester_gives_high_risk_the_strongest_model_in_every_job():
    found = choices("functional-test.yml")
    assert len(found) == 2
    assert all(high == "claude-opus-5-6" and low == "claude-sonnet-5-6" for high, low in found)


def test_reviewer_is_the_other_model_than_the_builder_in_every_job():
    found = choices("review.yml")
    assert len(found) == 2
    assert all(high == "claude-sonnet-5-6" and low == "claude-opus-5-6" for high, low in found)


@pytest.mark.parametrize("name", ["functional-test.yml", "review.yml"])
def test_no_workflow_model_is_left_on_the_old_generation(name):
    text = (ROOT / ".github" / "workflows" / name).read_text()
    assert "claude-opus-5-5" not in text
    assert "claude-sonnet-5-5" not in text


@pytest.mark.parametrize("name", ["functional-test.yml", "review.yml"])
def test_every_workflow_model_has_a_price(name):
    for pair in choices(name):
        for model in pair:
            assert model in model_price.PER_MILLION
